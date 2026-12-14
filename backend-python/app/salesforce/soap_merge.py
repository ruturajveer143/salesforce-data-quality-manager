import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import quote
from xml.sax.saxutils import escape as xml_escape
import httpx
from app.matching.matching_config import get_matching_fields_for_object
from app.matching.field_eligibility import (
    build_field_meta_map,
    is_survivorship_eligible_field,
    lookup_field_meta,
)
from app.salesforce.domain_util import (
    SAFE_FIELD_RE,
    SAFE_SF_ID_RE,
    SAFE_SOBJECT_RE,
    validate_sf_id,
    validate_sobject_name,
)
from app.recovery.snapshot_service import snapshot_service
from app.salesforce.oauth import salesforce_oauth_service
from app.salesforce.record_service import (
    AUXILIARY_UNSUPPORTED_SUFFIXES,
    evaluate_object_capabilities,
    is_custom_consolidation_opted_in,
    salesforce_record_service,
)
from app.salesforce.token_storage import oauth_token_storage

# Salesforce limits: a native merge accepts at most 3 records (1 master + 2 victims) per call.
SOAP_MAX_RECORDS_PER_CALL = 3
SOAP_MAX_VICTIMS_PER_CALL = SOAP_MAX_RECORDS_PER_CALL - 1
# Cascade-delete safety sweep: cap the number of child relationships inspected per merge.
MAX_CASCADE_CHILD_RELATIONSHIPS = 60
_CHILD_RECORD_LABEL_FIELDS = ("Name", "CaseNumber", "Subject", "Invoice_Number__c", "Title")


def _ceil_div(value: int, divisor: int) -> int:
    return -(-int(value) // int(divisor or 1))


class KeySelectionError(ValueError):
    """Raised when a requested record-to-keep does not belong to the duplicate cluster."""

    def __init__(self, message: str, code: str = "INVALID_MASTER_RECORD", status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class StaleRecordError(RuntimeError):
    """Raised (HTTP 409) when a Salesforce record changed after the scan/preview that was approved."""

    def __init__(self, message: str, stale_ids: Optional[List[str]] = None, field_name: Optional[str] = None):
        super().__init__(message)
        self.stale_ids = stale_ids or []
        self.field_name = field_name
        self.code = "STALE_RECORD"
        # Documented contract: stale writes are a 409 conflict, never a 5xx.
        self.status_code = 409


class MergeExecutionError(RuntimeError):
    """Structured error carrying partial merge progress, transience, and uncertainty flags."""

    def __init__(
        self,
        message: str,
        merged_so_far: Optional[List[str]] = None,
        remaining_victims: Optional[List[str]] = None,
        is_transient: bool = False,
        is_uncertain: bool = False,
        status_code: Optional[int] = None,
        code: Optional[str] = None,
        rounds_completed: int = 0,
        master_values_applied: Optional[List[str]] = None,
    ):
        super().__init__(message)
        self.merged_so_far = merged_so_far or []
        self.remaining_victims = remaining_victims or []
        self.is_transient = is_transient
        self.is_uncertain = is_uncertain
        self.status_code = status_code
        self.code = code
        self.rounds_completed = rounds_completed
        self.master_values_applied = master_values_applied or []
        # "PARTIAL" once at least one round/record was durably merged before the failure.
        self.status = "PARTIAL" if self.merged_so_far else "FAILED"


class CascadeDeleteBlockedError(MergeExecutionError):
    """
    Raised before any write when a losing record still owns cascade-delete (master-detail) children.

    Deleting such a record would cascade-delete every child row, so the merge is refused and the
    offending child object(s) plus sample records are reported to the operator.
    """

    def __init__(
        self,
        message: str,
        child_impacts: Optional[List[Dict[str, Any]]] = None,
        remaining_victims: Optional[List[str]] = None,
    ):
        super().__init__(
            message,
            merged_so_far=[],
            remaining_victims=remaining_victims or [],
            is_transient=False,
            is_uncertain=False,
            status_code=409,
        )
        self.code = "CASCADE_DELETE_BLOCKED"
        self.child_impacts = child_impacts or []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "message": str(self),
            "childImpacts": self.child_impacts,
            "cascadeDeletedCount": sum(int(c.get("impactedCount") or 0) for c in self.child_impacts),
        }


class SalesforceSoapMergeClient:
    """
    Executes actual native Salesforce Merge operations for Account, Contact, or Lead
    via Salesforce Partner SOAP API (v60.0), with live preflight & post-merge state verification.
    """

    SUPPORTED_OBJECTS = {"Account", "Contact", "Lead"}
    TRANSIENT_HTTP_CODES = {429, 500, 502, 503, 504}
    TRANSIENT_SF_TOKENS = (
        "UNABLE_TO_LOCK_ROW",
        "REQUEST_RUNNING_TOO_LONG",
        "SERVER_UNAVAILABLE",
        "TOO_MANY_APEX_REQUESTS",
    )

    def __init__(self, oauth_service=None, token_storage=None, record_service=None):
        self.oauth_service = oauth_service or salesforce_oauth_service
        self.token_storage = token_storage or oauth_token_storage
        self.record_service = record_service or salesforce_record_service

    def _extract_xml_tag(self, xml_str: str, tag_name: str) -> str:
        match = re.search(rf"<(?:\w+:)?{tag_name}>(.*?)</(?:\w+:)?{tag_name}>", xml_str, re.DOTALL | re.IGNORECASE)
        return match.group(1).strip() if match else ""

    def _is_soap_success(self, xml_str: str) -> bool:
        return bool(re.search(r"<(?:\w+:)?success>\s*true\s*</(?:\w+:)?success>", xml_str, re.IGNORECASE))

    # ------------------------------------------------------------------
    # Wave 1 safety helpers: cascade-delete guard, pre-merge snapshot,
    # staleness verification, and partial-round accounting.
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_expected_values(expected: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        """Accepts both {recordId: {field: value}} and the extension's {recordId: {'fields': {...}}} shape."""
        normalized: Dict[str, Dict[str, Any]] = {}
        if not isinstance(expected, dict):
            return normalized
        for rid, payload in expected.items():
            clean_id = str(rid or "").strip()
            if not clean_id or not isinstance(payload, dict):
                continue
            fields = payload.get("fields") if isinstance(payload.get("fields"), dict) else payload
            kept = {
                str(k): v for k, v in fields.items()
                if isinstance(k, str) and k not in ("attributes", "Id", "id", "fields")
            }
            if kept:
                normalized[clean_id] = kept
        return normalized

    @staticmethod
    def records_match(baseline: Optional[Dict[str, Any]], live: Optional[Dict[str, Any]]) -> bool:
        """Field-aware comparison used by the optimistic-concurrency gates (case-insensitive for text)."""
        def _norm(value: Any) -> Any:
            if value is None:
                return ""
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return value
            if isinstance(value, (dict, list)):
                return value
            return str(value).strip().lower()

        return _norm(baseline) == _norm(live)

    @classmethod
    def find_stale_fields(
        cls,
        baseline: Optional[Dict[str, Any]],
        live: Optional[Dict[str, Any]],
        fields: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """
        Compares a scan-time record snapshot against the live record and returns the list of
        field names that changed (or whose SystemModstamp/LastModifiedDate changed).

        ``fields`` is the specific subset the merge will write; if omitted every compared field
        that disagrees is reported. ``__record_modified__`` signals a record-level change.
        """
        if not isinstance(baseline, dict) or not isinstance(live, dict):
            return []
        stale: List[str] = []
        for marker in ("SystemModstamp", "LastModifiedDate"):
            if marker in baseline and marker in live and baseline.get(marker) != live.get(marker):
                stale.append("__record_modified__")
                break
        candidates = fields if isinstance(fields, dict) else baseline
        for field_name in candidates.keys():
            if field_name in ("attributes", "Id", "id", "fields", "__record_modified__"):
                continue
            if field_name not in baseline or field_name not in live:
                continue
            if not cls.records_match(baseline.get(field_name), live.get(field_name)):
                stale.append(field_name)
        # De-duplicate while preserving order.
        return list(dict.fromkeys(stale))

    async def verify_expected_values(
        self,
        s_object_type: str,
        expected_values: Optional[Dict[str, Any]],
        force_refresh: bool = True,
    ) -> None:
        """
        Optimistic-concurrency gate (Findings B-2 / Q-3). Re-reads every target record from
        Salesforce and raises StaleRecordError when any approved field no longer matches the
        value captured when the proposal was generated.
        """
        normalized = self._normalize_expected_values(expected_values)
        if not normalized:
            return
        for rid, expected_fields in normalized.items():
            live = await self.record_service.get_record(s_object_type, rid, force_refresh=force_refresh)
            if not live:
                raise StaleRecordError(
                    f"Record {rid} no longer exists on the connected org; the approved change is stale.",
                    stale_ids=[rid],
                )
            changed = self.find_stale_fields(expected_fields, live, expected_fields)
            changed = [c for c in changed if c != "__record_modified__"]
            if changed:
                raise StaleRecordError(
                    f"Record {rid} changed since the scan ({', '.join(changed)}). "
                    "Re-run the scan and re-approve before applying this change.",
                    stale_ids=[rid],
                    field_name=changed[0],
                )

    async def create_pre_merge_snapshot(
        self,
        s_object_type: str,
        records: List[Dict[str, Any]],
        org_id: str,
    ) -> Optional[str]:
        """
        Writes a pre-merge recovery snapshot (Finding B-1 item 5). Failure to snapshot blocks the
        merge, because an unrecoverable delete must never be executed.
        """
        if not records:
            return None
        try:
            snap = snapshot_service.create_snapshot(
                org_id=org_id,
                s_object_type=s_object_type,
                name=f"{s_object_type} Pre-Merge Snapshot (automatic)",
                records=[dict(r) for r in records],
            )
            return snap.get("snapshotId")
        except Exception as exc:  # noqa: BLE001 - any failure must abort the merge
            raise MergeExecutionError(
                f"Aborting merge: could not write the pre-merge snapshot ({exc})",
                status_code=500,
                code="SNAPSHOT_FAILED",
            ) from exc

    async def _collect_snapshot_records(
        self,
        canonical: str,
        master_record_id: str,
        secondary_record_ids: List[str],
        provided: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """Collects the live records that a custom consolidation is about to modify/delete."""
        by_id: Dict[str, Dict[str, Any]] = {}
        for rec in provided or []:
            if isinstance(rec, dict) and rec.get("Id"):
                by_id[str(rec["Id"])] = dict(rec)
        for rid in [master_record_id, *secondary_record_ids]:
            if rid in by_id:
                continue
            try:
                live = await self.record_service.get_record(canonical, rid, force_refresh=True)
            except Exception:
                live = None
            if isinstance(live, dict):
                by_id[rid] = dict(live)
        return list(by_id.values())

    async def _query_child_count(
        self,
        client: "httpx.AsyncClient",
        instance_url: str,
        headers: Dict[str, str],
        child_obj: str,
        field_name: str,
        victim_ids: List[str],
    ) -> int:
        id_list = ",".join(f"'{vid}'" for vid in victim_ids)
        soql = f"SELECT COUNT() FROM {child_obj} WHERE {field_name} IN ({id_list})"
        resp = await client.get(
            f"{instance_url}/services/data/v60.0/query?q={quote(soql)}",
            headers=headers,
        )
        if resp.status_code != 200:
            raise MergeExecutionError(
                f"Aborting merge: cannot verify cascade-delete children on {child_obj}.{field_name} "
                f"(HTTP {resp.status_code}: {resp.text[:200]}). Losing records were NOT deleted.",
                remaining_victims=list(victim_ids),
                status_code=resp.status_code,
                code="CHILD_QUERY_FAILED",
            )
        return int(resp.json().get("totalSize", 0) or 0)

    async def preflight_cascade_delete_guard(
        self,
        s_object_type: str,
        master_record_id: str,
        secondary_record_ids: List[str],
        desc_meta: Optional[Dict[str, Any]] = None,
        client: Optional["httpx.AsyncClient"] = None,
        instance_url: Optional[str] = None,
        token: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Finding B-1: before any non-native consolidation deletes a losing record, count its
        cascade-delete (master-detail) children. Any non-zero count aborts the merge.

        Returns {"cascadeDeleteChildren": [...], "reparentableChildren": [...]} where the first
        list is empty on success. Raises CascadeDeleteBlockedError when children would be lost.
        """
        canonical = self.record_service.canonicalize_object(s_object_type)
        if desc_meta is None:
            try:
                desc_meta = await self.record_service.describe_object(canonical)
            except Exception as exc:  # noqa: BLE001
                raise MergeExecutionError(
                    f"Aborting merge: cannot read describe metadata for {canonical} ({exc}). "
                    "Losing records were NOT deleted.",
                    remaining_victims=list(secondary_record_ids),
                    code="DESCRIBE_FAILED",
                ) from exc

        victim_ids = [validate_sf_id(vid, "secondaryRecordIds[]") for vid in secondary_record_ids]
        child_rels = [
            cr for cr in (desc_meta or {}).get("childRelationships", []) or []
            if cr.get("childSObject") and cr.get("field") and not cr.get("deprecatedAndHidden")
        ]
        cascade_rels = [cr for cr in child_rels if bool(cr.get("cascadeDelete"))]
        report: Dict[str, Any] = {
            "sObjectType": canonical,
            "cascadeDeleteChildren": [],
            "reparentableChildren": [],
            "truncated": False,
        }
        if not cascade_rels or not victim_ids:
            return report

        if len(cascade_rels) > MAX_CASCADE_CHILD_RELATIONSHIPS:
            report["truncated"] = True
        cascade_rels = cascade_rels[:MAX_CASCADE_CHILD_RELATIONSHIPS]

        active = self.token_storage.get_active_authorization()
        if not active or active.is_mock:
            # Live-only guard: without an org we cannot count children, so fail safe.
            raise MergeExecutionError(
                "Aborting merge: cascade-delete child verification requires a live Salesforce org.",
                remaining_victims=list(victim_ids),
                code="CASCADE_GUARD_UNAVAILABLE",
            )

        resolved_instance = (instance_url or active.instance_url).rstrip("/")
        resolved_token = token or await self.oauth_service.ensure_valid_access_token()
        if not resolved_token:
            raise MergeExecutionError(
                "Aborting merge: no Salesforce access token available for cascade-delete verification.",
                remaining_victims=list(victim_ids),
                code="CASCADE_GUARD_UNAVAILABLE",
            )
        resolved_headers = headers or {"Authorization": f"Bearer {resolved_token}", "Accept": "application/json"}

        async def _run(active_client: "httpx.AsyncClient") -> Dict[str, Any]:
            blocking: List[Dict[str, Any]] = []
            for cr in cascade_rels:
                child_obj = str(cr.get("childSObject"))
                field_name = str(cr.get("field"))
                if not SAFE_SOBJECT_RE.fullmatch(child_obj) or not SAFE_FIELD_RE.fullmatch(field_name):
                    continue
                if any(child_obj.endswith(sfx) for sfx in AUXILIARY_UNSUPPORTED_SUFFIXES):
                    continue
                count = await self._query_child_count(
                    active_client, resolved_instance, resolved_headers, child_obj, field_name, victim_ids
                )
                if count <= 0:
                    continue
                samples: List[Dict[str, Any]] = []
                label_field = "Id"
                for candidate in _CHILD_RECORD_LABEL_FIELDS:
                    soql = (
                        f"SELECT Id, {candidate} FROM {child_obj} "
                        f"WHERE {field_name} IN ({','.join(chr(39) + v + chr(39) for v in victim_ids)}) LIMIT 5"
                    )
                    sample_resp = await active_client.get(
                        f"{resolved_instance}/services/data/v60.0/query?q={quote(soql)}",
                        headers=resolved_headers,
                    )
                    if sample_resp.status_code == 200:
                        label_field = candidate
                        for row in sample_resp.json().get("records", []) or []:
                            samples.append({
                                "recordId": row.get("Id"),
                                "recordName": str(row.get(label_field) or row.get("Id")),
                                "childSObjectType": child_obj,
                                "fieldName": field_name,
                            })
                        break
                blocking.append({
                    "childSObjectType": child_obj,
                    "fieldName": field_name,
                    "relationshipName": cr.get("relationshipName") or child_obj,
                    "impactedCount": count,
                    "sampleRecords": samples,
                    "actionSummary": "Cannot Automatically Preserve",
                })
            report["cascadeDeleteChildren"] = blocking
            return report

        if client is not None:
            # Caller supplied the client (the consolidation path always does). The guard must still
            # RAISE on blocking children, otherwise the caller would happily go on to DELETE the
            # losing records that still own master-detail data.
            result = await _run(client)
        else:
            async with httpx.AsyncClient(timeout=30.0) as owned_client:
                result = await _run(owned_client)

        if result["cascadeDeleteChildren"]:
            detail = "; ".join(
                f"{b['childSObjectType']} ({b['impactedCount']} record(s) via {b['fieldName']})"
                for b in result["cascadeDeleteChildren"]
            )
            raise CascadeDeleteBlockedError(
                f"MERGE ABORTED: deleting the duplicate record(s) would cascade-delete related "
                f"master-detail records: {detail}. Reparent or delete those child records first.",
                child_impacts=result["cascadeDeleteChildren"],
                remaining_victims=list(victim_ids),
            )
        return result

    async def validate_merge_permissions(self, s_object_type: str) -> Dict[str, Any]:
        canonical = self.record_service.canonicalize_object(s_object_type)
        active = self.token_storage.get_active_authorization()
        if not active:
            return {"ok": False, "reason": "No active Salesforce organization connected"}
        if active.is_mock:
            return {"ok": False, "reason": "Live Salesforce merge is forbidden on mock org fixtures"}

        desc = await self.record_service.describe_object(canonical)
        caps = evaluate_object_capabilities(desc)
        if canonical in self.SUPPORTED_OBJECTS:
            updateable = desc.get("updateable", True)
            deletable = desc.get("deletable", True)
            mergeable = desc.get("mergeable", True)
            if not (updateable and deletable and mergeable):
                return {
                    "ok": False,
                    "reason": (
                        f"Insufficient permissions on {canonical}: "
                        f"updateable={updateable}, deletable={deletable}, mergeable={mergeable}"
                    ),
                }
            return {
                "ok": True,
                "canonical": canonical,
                "orgId": active.org_id,
                "mergeStrategy": "NATIVE_SOAP",
            }

        if not caps.get("mergeSupported"):
            return {
                "ok": False,
                "reason": caps.get("unsupportedReason") or f"Object {canonical} does not support merge or consolidation",
            }
        return {
            "ok": True,
            "canonical": canonical,
            "orgId": active.org_id,
            "mergeStrategy": caps.get("mergeStrategy", "CUSTOM_CONSOLIDATION"),
        }

    async def analyze_child_impact(
        self,
        s_object_type: str,
        master_record_id: str,
        secondary_record_ids: List[str],
    ) -> List[Dict[str, Any]]:
        """
        Inspects Salesforce Describe childRelationships, classifies supported vs unsupported
        reparenting behavior honestly, counts impacted child records, and fetches sample record names.
        """
        canonical = self.record_service.canonicalize_object(s_object_type)
        try:
            desc = await self.record_service.describe_object(canonical)
        except Exception:
            return []

        child_rels = desc.get("childRelationships", []) or []
        candidates: List[Dict[str, Any]] = []
        is_native = canonical in self.SUPPORTED_OBJECTS

        for cr in child_rels:
            child_obj = str(cr.get("childSObject") or "")
            field_name = str(cr.get("field") or "")
            rel_name = str(cr.get("relationshipName") or child_obj)
            if not child_obj or not field_name or cr.get("deprecatedAndHidden"):
                continue
            if any(child_obj.endswith(sfx) for sfx in AUXILIARY_UNSUPPORTED_SUFFIXES):
                continue

            cascade_del = bool(cr.get("cascadeDelete", False))
            supported = bool(is_native or (not cascade_del))
            warning_reason = None
            if not supported:
                warning_reason = (
                    f"{child_obj} has a cascade-delete / master-detail constraint on {canonical} "
                    "and cannot be automatically reparented."
                )

            candidates.append({
                "childSObjectType": child_obj,
                "fieldName": field_name,
                "relationshipName": rel_name,
                "impactedCount": 0,
                "supported": supported,
                "actionSummary": "Reparent to Record to Keep" if supported else "Cannot Automatically Preserve",
                "warningReason": warning_reason,
                "sampleRecords": [],
            })

        # Prioritize common CRM / custom child relationships
        priority_children = {"Opportunity", "Case", "Contact", "Account", "Task", "Event", "Note", "Attachment"}
        candidates.sort(
            key=lambda c: (
                0 if c["supported"] else 1,
                0 if c["childSObjectType"] in priority_children else (1 if c["childSObjectType"].endswith("__c") else 2),
                c["childSObjectType"],
            )
        )
        top_candidates = candidates[:8]

        active = self.token_storage.get_active_authorization()
        if not active or active.is_mock or not secondary_record_ids:
            return top_candidates

        token = await self.oauth_service.ensure_valid_access_token()
        if not token:
            return top_candidates

        id_list = ",".join(f"'{vid}'" for vid in secondary_record_ids if SAFE_SF_ID_RE.fullmatch(str(vid or "")))
        if not id_list:
            return top_candidates

        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        clean_instance = active.instance_url.rstrip("/")
        async with httpx.AsyncClient(timeout=15.0) as client:
            for item in top_candidates:
                child_obj = item["childSObjectType"]
                field_name = item["fieldName"]
                if not SAFE_SOBJECT_RE.fullmatch(child_obj) or not SAFE_FIELD_RE.fullmatch(field_name):
                    continue
                try:
                    soql = f"SELECT COUNT() FROM {child_obj} WHERE {field_name} IN ({id_list})"
                    r = await client.get(f"{clean_instance}/services/data/v60.0/query?q={quote(soql)}", headers=headers)
                    if r.status_code == 200:
                        cnt = int(r.json().get("totalSize", 0))
                        item["impactedCount"] = cnt
                        if cnt > 0:
                            name_col = "CaseNumber" if child_obj == "Case" else ("Subject" if child_obj in ("Task", "Event") else "Name")
                            sample_soql = f"SELECT Id, {name_col}, {field_name} FROM {child_obj} WHERE {field_name} IN ({id_list}) LIMIT 5"
                            sr = await client.get(f"{clean_instance}/services/data/v60.0/query?q={quote(sample_soql)}", headers=headers)
                            if sr.status_code == 200:
                                for row in sr.json().get("records", []):
                                    rec_name = row.get(name_col) or row.get("Id")
                                    item["sampleRecords"].append({
                                        "recordId": row.get("Id"),
                                        "recordName": str(rec_name),
                                        "childSObjectType": child_obj,
                                        "relationshipName": item["relationshipName"],
                                        "originalParentId": row.get(field_name),
                                        "supported": item["supported"],
                                        "actionTaken": "Reparent to Record to Keep" if item["supported"] else "Cannot Automatically Preserve",
                                    })
                except Exception:
                    pass
        return top_candidates

    async def verify_records_state(
        self,
        s_object_type: str,
        record_ids: List[str]
    ) -> Dict[str, Dict[str, Any]]:
        """
        Queries Salesforce /queryAll (including Recycle Bin) to determine exact live state
        (IsDeleted, MasterRecordId) for each record ID.
        """
        canonical = validate_sobject_name(self.record_service.canonicalize_object(s_object_type))
        active = self.token_storage.get_active_authorization()
        if not active or active.is_mock:
            raise PermissionError("Live Salesforce verification unavailable for disconnected or mock org")

        token = await self.oauth_service.ensure_valid_access_token()
        if not token:
            raise RuntimeError("Salesforce access token unavailable")

        clean_ids = list(dict.fromkeys(
            validate_sf_id(rid, "recordIds[]") for rid in record_ids if rid and str(rid).strip()
        ))
        if not clean_ids:
            return {}

        id_list = ",".join(f"'{rid}'" for rid in clean_ids)
        fields = "Id, IsDeleted, MasterRecordId" if canonical in self.SUPPORTED_OBJECTS else "Id, IsDeleted"
        soql = f"SELECT {fields} FROM {canonical} WHERE Id IN ({id_list})"
        url = f"{active.instance_url.rstrip('/')}/services/data/v60.0/queryAll?q={quote(soql)}"
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code != 200:
                raise RuntimeError(f"Salesforce queryAll state check failed (HTTP {resp.status_code}): {resp.text}")
            recs = resp.json().get("records", [])
            return {r["Id"]: r for r in recs if "Id" in r}

    async def execute_native_merge(
        self,
        s_object_type: str,
        master_record_id: str,
        secondary_record_ids: List[str],
        surviving_fields: Optional[Dict[str, Any]] = None,
        allow_mock: bool = False,
        expected_original_values: Optional[Dict[str, Any]] = None,
        master_preview_values: Optional[Dict[str, Any]] = None,
        records_for_snapshot: Optional[List[Dict[str, Any]]] = None,
        progress_callback: Optional[Any] = None,
    ) -> Dict[str, Any]:
        canonical = validate_sobject_name(self.record_service.canonicalize_object(s_object_type))
        if not master_record_id or not str(master_record_id).strip():
            raise ValueError("masterRecordId cannot be null or empty")
        if not secondary_record_ids:
            raise ValueError("secondaryRecordIds must contain at least one duplicate record ID")
        master_record_id = str(master_record_id).strip()
        secondary_record_ids = [str(v).strip() for v in secondary_record_ids if v and str(v).strip()]
        if not secondary_record_ids:
            raise ValueError("secondaryRecordIds must contain at least one duplicate record ID")
        if master_record_id in secondary_record_ids:
            raise ValueError("masterRecordId cannot also appear in secondaryRecordIds")

        start_time = time.time()
        active = self.token_storage.get_active_authorization()

        if active and active.is_mock:
            if not allow_mock:
                raise PermissionError("Live Salesforce merge is forbidden on mock org fixtures")
            duration_ms = int((time.time() - start_time) * 1000)
            duration_ms = max(120, duration_ms)
            op_type = "SIMULATED_SOAP_MERGE" if canonical in self.SUPPORTED_OBJECTS else "SIMULATED_CUSTOM_CONSOLIDATION"
            return {
                "status": "SUCCESS",
                "sObjectType": canonical,
                "masterRecordId": master_record_id,
                "secondaryRecordIds": secondary_record_ids,
                "mergedRecordIds": secondary_record_ids,
                "operationType": op_type,
                "source": "MOCK",
                "isMock": True,
                "durationMs": max(120, duration_ms),
                "executedAt": datetime.now(timezone.utc).isoformat(),
                "message": f"[FIXTURE] Mock merge executed for {len(secondary_record_ids)} record(s) into {master_record_id}",
            }

        # Strict 15/18-char Salesforce ID validation for all live SOAP/SOQL/REST operations
        master_record_id = validate_sf_id(master_record_id, "masterRecordId")
        secondary_record_ids = [validate_sf_id(vid, "secondaryRecordIds[]") for vid in secondary_record_ids]

        token = await self.oauth_service.ensure_valid_access_token()
        if not token or not active:
            raise RuntimeError("Salesforce is not connected. Connect via OAuth before executing merge.")

        desc_meta = None
        try:
            desc_meta = await self.record_service.describe_object(canonical)
        except Exception:
            desc_meta = None

        # Optimistic-concurrency gate (Finding B-2 / Q-3): the client-supplied snapshot of the
        # records (and of the values used to build the merge preview) must still match Salesforce.
        if expected_original_values:
            await self.verify_expected_values(canonical, expected_original_values, force_refresh=True)
        if master_preview_values:
            await self.verify_expected_values(
                canonical,
                {master_record_id: master_preview_values},
                force_refresh=False,
            )

        if canonical not in self.SUPPORTED_OBJECTS:
            caps = evaluate_object_capabilities(desc_meta) if desc_meta else {"mergeSupported": False}
            if not caps.get("mergeSupported"):
                raise ValueError(
                    caps.get("unsupportedReason")
                    or f"Object {canonical} does not support native merge or custom consolidation"
                )
            if not is_custom_consolidation_opted_in(canonical):
                raise ValueError(
                    f"NON_NATIVE_MERGE_NOT_OPTED_IN: {canonical} has no native Salesforce merge and "
                    "custom consolidation must be explicitly enabled via "
                    "DQM_CUSTOM_CONSOLIDATION_OBJECTS before duplicates can be deleted."
                )
            # Finding D-2: an operator-configured matching field set is mandatory for objects that
            # have no native merge. Without it there is no reviewed definition of "duplicate" and
            # deleting a record would be an unreviewable data loss.
            if get_matching_fields_for_object(canonical) is None:
                raise ValueError(
                    f"MATCHING_FIELDS_NOT_CONFIGURED: {canonical} has no native Salesforce merge. "
                    "Configure the duplicate-matching fields for this object before consolidating "
                    "records (DQM matching settings -> custom object matching fields)."
                )
            snapshot_records = await self._collect_snapshot_records(
                canonical, master_record_id, secondary_record_ids, records_for_snapshot
            )
            snapshot_id = await self.create_pre_merge_snapshot(
                canonical, snapshot_records, active.org_id or "UNKNOWN_ORG"
            )
            result = await self._execute_custom_object_consolidation(
                canonical=canonical,
                master_record_id=master_record_id,
                secondary_record_ids=secondary_record_ids,
                surviving_fields=surviving_fields,
                desc_meta=desc_meta,
                instance_url=active.instance_url.rstrip("/"),
                token=token,
                start_time=start_time,
                expected_original_values=expected_original_values,
            )
            result["preMergeSnapshotId"] = snapshot_id
            return result

        clean_instance = active.instance_url.rstrip("/")
        meta_map = build_field_meta_map(desc_meta)

        # 1. Update surviving fields on master record via REST PATCH if provided (strictly exclude non-updateable/system/calculated fields)
        if surviving_fields:
            patch_fields = {
                k: v for k, v in surviving_fields.items()
                if is_survivorship_eligible_field(k, lookup_field_meta(k, meta_map))
            }
            if patch_fields:
                patch_url = f"{clean_instance}/services/data/v60.0/sobjects/{canonical}/{master_record_id}"
                patch_headers = {
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json"
                }
                try:
                    async with httpx.AsyncClient(timeout=30.0) as client:
                        patch_res = await client.patch(patch_url, json=patch_fields, headers=patch_headers)
                        if patch_res.status_code not in (200, 204):
                            is_trans = patch_res.status_code in self.TRANSIENT_HTTP_CODES or any(
                                t in patch_res.text for t in self.TRANSIENT_SF_TOKENS
                            )
                            raise MergeExecutionError(
                                f"Failed to update master record surviving fields before merge: HTTP {patch_res.status_code} {patch_res.text}",
                                merged_so_far=[],
                                remaining_victims=list(secondary_record_ids),
                                is_transient=is_trans,
                                is_uncertain=False,
                                status_code=patch_res.status_code,
                            )
                except (httpx.ConnectError, httpx.ConnectTimeout) as conn_err:
                    raise MergeExecutionError(
                        f"Transient connection error during master PATCH: {conn_err}",
                        remaining_victims=list(secondary_record_ids),
                        is_transient=True,
                        is_uncertain=False,
                    ) from conn_err
                except (httpx.ReadTimeout, httpx.RemoteProtocolError, httpx.ReadError) as io_err:
                    raise MergeExecutionError(
                        f"Uncertain network timeout during master PATCH: {io_err}",
                        remaining_victims=list(secondary_record_ids),
                        is_transient=True,
                        is_uncertain=True,
                    ) from io_err

        # 2. Salesforce SOAP merge accepts at most 3 records (1 master + 2 victims) per call, so a
        #    cluster of 4+ duplicates requires multiple rounds. Progress is recorded after every
        #    successful round (Finding B-3) so a later failure can never be reported as a plain
        #    FAILED with no trace of the records already merged.
        all_merged_ids: List[str] = []
        remaining_victims = list(secondary_record_ids)
        soap_endpoint = f"{clean_instance}/services/Soap/u/v60.0"
        chunks_executed = 0
        rounds: List[Dict[str, Any]] = []
        applied_master_fields = sorted(
            k for k in (surviving_fields or {})
            if is_survivorship_eligible_field(k, lookup_field_meta(k, meta_map))
        )

        async with httpx.AsyncClient(timeout=45.0) as client:
            while remaining_victims:
                chunk = remaining_victims[:SOAP_MAX_VICTIMS_PER_CALL]
                tail = remaining_victims[SOAP_MAX_VICTIMS_PER_CALL:]
                safe_token = xml_escape(token)
                safe_canonical = xml_escape(canonical)
                safe_master = xml_escape(master_record_id)
                victim_tags = "".join(
                    f"<urn:recordToMergeIds>{xml_escape(vid)}</urn:recordToMergeIds>\n" for vid in chunk
                )

                soap_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/"
                  xmlns:urn="urn:partner.soap.sforce.com"
                  xmlns:ens="urn:sobject.partner.soap.sforce.com">
    <soapenv:Header>
        <urn:SessionHeader>
            <urn:sessionId>{safe_token}</urn:sessionId>
        </urn:SessionHeader>
    </soapenv:Header>
    <soapenv:Body>
        <urn:merge>
            <urn:request>
                <urn:masterRecord>
                    <ens:type>{safe_canonical}</ens:type>
                    <ens:Id>{safe_master}</ens:Id>
                </urn:masterRecord>
                {victim_tags}
            </urn:request>
        </urn:merge>
    </soapenv:Body>
</soapenv:Envelope>"""

                headers = {"Content-Type": "text/xml; charset=UTF-8", "SOAPAction": "merge"}

                try:
                    # Wave 2 / F-4: mutations are routed through the shared API limit guard.
                    soap_res = await self._guarded_write(
                        client=client,
                        org_id=str(active.org_id) if active else "",
                        method="POST",
                        url=soap_endpoint,
                        headers=headers,
                        content=soap_xml.encode("utf-8"),
                    )
                    # Wave 2 / F-5: a SOAP session can expire mid-merge; refresh once and retry the
                    # exact same round (the request was rejected, so nothing was merged).
                    if self._is_invalid_session(soap_res):
                        # A token that is still "valid" in RAM is exactly the problem here, so force
                        # a refresh first and only then re-read the session token.
                        org_for_refresh = getattr(active, "org_id", None)
                        new_token = None
                        refresh_fn = getattr(self.oauth_service, "refresh_access_token", None)
                        if refresh_fn is not None:
                            try:
                                refreshed = bool(await refresh_fn(org_for_refresh))
                            except Exception:
                                refreshed = False
                            if refreshed:
                                new_token = await self.oauth_service.ensure_valid_access_token(
                                    org_for_refresh
                                )
                        if not new_token:
                            candidate = await self.oauth_service.ensure_valid_access_token(
                                org_for_refresh
                            )
                            if candidate and candidate != token:
                                new_token = candidate
                        if not new_token or new_token == token:
                            raise MergeExecutionError(
                                "Salesforce session expired during merge (INVALID_SESSION_ID) and "
                                "could not be refreshed. Reconnect the org and re-approve.",
                                merged_so_far=list(all_merged_ids),
                                remaining_victims=chunk + tail,
                                is_transient=False,
                                is_uncertain=False,
                                code="SESSION_EXPIRED",
                                rounds_completed=chunks_executed,
                                master_values_applied=applied_master_fields,
                            )
                        token = new_token
                        retry_xml = soap_xml.replace(safe_token, xml_escape(new_token))
                        soap_res = await self._guarded_write(
                            client=client,
                            org_id=str(active.org_id) if active else "",
                            method="POST",
                            url=soap_endpoint,
                            headers=headers,
                            content=retry_xml.encode("utf-8"),
                        )
                except (httpx.ConnectError, httpx.ConnectTimeout) as conn_err:
                    raise MergeExecutionError(
                        f"Transient connection failure during SOAP merge round {chunks_executed + 1}: {conn_err}",
                        merged_so_far=list(all_merged_ids),
                        remaining_victims=chunk + tail,
                        is_transient=True,
                        is_uncertain=bool(all_merged_ids),
                        code="PARTIAL_MERGE" if all_merged_ids else "MERGE_CONNECT_FAILED",
                        rounds_completed=chunks_executed,
                        master_values_applied=applied_master_fields,
                    ) from conn_err
                except (httpx.ReadTimeout, httpx.RemoteProtocolError, httpx.ReadError) as io_err:
                    # Request may have reached Salesforce; state must be verified before retry!
                    raise MergeExecutionError(
                        f"Uncertain timeout/protocol error during SOAP merge round {chunks_executed + 1}: {io_err}",
                        merged_so_far=list(all_merged_ids),
                        remaining_victims=chunk + tail,
                        is_transient=True,
                        is_uncertain=True,
                        code="PARTIAL_MERGE" if all_merged_ids else "MERGE_TIMEOUT",
                        rounds_completed=chunks_executed,
                        master_values_applied=applied_master_fields,
                    ) from io_err

                resp_body = soap_res.text
                if soap_res.status_code != 200 or not self._is_soap_success(resp_body):
                    err_msg = f"Salesforce SOAP merge failed (HTTP {soap_res.status_code})"
                    if "<message>" in resp_body or ":message>" in resp_body:
                        err_msg = self._extract_xml_tag(resp_body, "message") or err_msg
                    elif "<faultstring>" in resp_body or ":faultstring>" in resp_body:
                        err_msg = self._extract_xml_tag(resp_body, "faultstring") or err_msg

                    is_trans = soap_res.status_code in self.TRANSIENT_HTTP_CODES or any(
                        t in resp_body for t in self.TRANSIENT_SF_TOKENS
                    )
                    raise MergeExecutionError(
                        (
                            f"Salesforce Live Merge FAILED on round {chunks_executed + 1} of "
                            f"{chunks_executed + 1 + _ceil_div(len(chunk + tail), SOAP_MAX_VICTIMS_PER_CALL)}: {err_msg}"
                        ),
                        merged_so_far=list(all_merged_ids),
                        remaining_victims=chunk + tail,
                        is_transient=is_trans,
                        is_uncertain=False,
                        status_code=soap_res.status_code,
                        code="PARTIAL_MERGE" if all_merged_ids else "MERGE_FAILED",
                        rounds_completed=chunks_executed,
                        master_values_applied=applied_master_fields,
                    )

                # Durable per-round bookkeeping: only records confirmed merged are recorded.
                all_merged_ids.extend(chunk)
                chunks_executed += 1
                rounds.append({
                    "round": chunks_executed,
                    "mergedRecordIds": list(chunk),
                    "remainingRecordIds": list(tail),
                    "status": "SUCCESS",
                })
                remaining_victims = tail
                if progress_callback is not None:
                    try:
                        progress_callback({
                            "mergedRecordIds": list(all_merged_ids),
                            "remainingRecordIds": list(tail),
                            "roundsCompleted": chunks_executed,
                            "status": "IN_PROGRESS",
                        })
                    except Exception:
                        pass

        # 3. Purge cached live records & scan caches
        self.record_service.clear_cache(canonical)

        duration_ms = int((time.time() - start_time) * 1000)

        return {
            "status": "SUCCESS",
            "sObjectType": canonical,
            "masterRecordId": master_record_id,
            "secondaryRecordIds": secondary_record_ids,
            "mergedRecordIds": all_merged_ids,
            "chunksExecuted": chunks_executed,
            "rounds": rounds,
            "masterValuesApplied": applied_master_fields,
            "operationType": "SALESFORCE_SOAP_MERGE",
            "source": "SALESFORCE_LIVE",
            "isMock": False,
            "durationMs": duration_ms,
            "executedAt": datetime.now(timezone.utc).isoformat(),
            "message": f"Live Salesforce merge completed successfully. {len(all_merged_ids)} record(s) merged into master {master_record_id} across {chunks_executed} SOAP round(s)."
        }

    async def _guarded_write(
        self,
        client: "httpx.AsyncClient",
        org_id: str,
        method: str,
        url: str,
        headers: Dict[str, str],
        content: Optional[bytes] = None,
        json_body: Optional[Dict[str, Any]] = None,
    ):
        """
        Wave 2 / F-4: routes a mutation through the shared API limit guard.

        The guard enforces pacing, the proactive pause threshold and the limit cooldown, so a merge
        can never be the request that silently exhausts the org's daily API budget.
        """
        from app.scanning.api_limit_guard import api_limit_guard

        api_limit_guard.ensure_write_allowed(org_id, operation=f"SOAP_{method}")
        # Dispatch through the verb methods (post/patch/delete) rather than the generic request(),
        # so both real httpx clients and test doubles that only implement verbs keep working.
        verb = getattr(client, method.strip().lower(), None) or getattr(client, "request")
        if json_body is not None:
            resp = await verb(url, json=json_body, headers=headers)
        elif content is not None:
            resp = await verb(url, content=content, headers=headers)
        else:
            resp = await verb(url, headers=headers)
        try:
            api_limit_guard.record_headers(org_id, resp.headers, is_scan=False)
        except Exception:
            pass
        return resp

    @staticmethod
    def _is_invalid_session(resp) -> bool:
        if resp is None:
            return False
        if resp.status_code == 401:
            return True
        try:
            body = resp.text or ""
        except Exception:
            return False
        up = body.upper()
        return "INVALID_SESSION_ID" in up or "SESSION EXPIRED OR INVALID" in up

    async def _execute_custom_object_consolidation(
        self,
        canonical: str,
        master_record_id: str,
        secondary_record_ids: List[str],
        surviving_fields: Optional[Dict[str, Any]],
        desc_meta: Optional[Dict[str, Any]],
        instance_url: str,
        token: str,
        start_time: float,
        expected_original_values: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Consolidates custom/non-native objects: PATCH surviving fields, reparent lookup children,
        then DELETE victims.

        Safety invariants (Finding B-1 / B-2 / B-3):
          * A cascade-delete (master-detail) child preflight runs BEFORE the first write and aborts
            the whole merge when any losing record still owns children that would be destroyed.
          * An approved record-to-keep that is not among the losing records becomes the last victim,
            so the final DELETE identifies it (and therefore prevents a fully silent data loss).
          * Every successful DELETE is recorded incrementally, so a later failure surfaces as
            PARTIAL with an explicit remaining set.
        """
        canonical = validate_sobject_name(canonical)
        master_record_id = validate_sf_id(master_record_id, "masterRecordId")
        secondary_record_ids = [validate_sf_id(vid, "secondaryRecordIds[]") for vid in secondary_record_ids]
        # Wave 2 / F-4: the consolidation's REST writes (PATCH/DELETE/reparent) are routed through the
        # API limit guard, which needs the org this consolidation belongs to.
        active = self.token_storage.get_active_authorization()
        if not secondary_record_ids:
            raise ValueError("secondaryRecordIds must contain at least one duplicate record ID")
        if master_record_id in secondary_record_ids:
            # The merge preview resolved a different record-to-keep than the duplicate cluster.
            # It cannot be reparented to itself, so consolidate it last and keep it.
            secondary_record_ids = [vid for vid in secondary_record_ids if vid != master_record_id] + [master_record_id]

        meta_map = build_field_meta_map(desc_meta)
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        reparented_count = 0
        deleted_ids: List[str] = []

        async with httpx.AsyncClient(timeout=30.0) as client:
            # 0. Cascade-delete guard (nothing has been written yet at this point)
            await self.preflight_cascade_delete_guard(
                s_object_type=canonical,
                master_record_id=master_record_id,
                secondary_record_ids=secondary_record_ids,
                desc_meta=desc_meta,
                client=client,
                instance_url=instance_url,
                token=token,
                headers=headers,
            )

            # 0b. Optimistic concurrency: the approved field snapshot must still match Salesforce
            if expected_original_values:
                for rid, expected_fields in self._normalize_expected_values(expected_original_values).items():
                    live = await self.record_service.get_record(canonical, rid, force_refresh=True)
                    if not live:
                        raise StaleRecordError(
                            f"Record {rid} no longer exists on the connected org; the approved merge is stale.",
                            stale_ids=[rid],
                        )
                    changed = [
                        c for c in self.find_stale_fields(expected_fields, live, expected_fields)
                        if c != "__record_modified__"
                    ]
                    if changed:
                        raise StaleRecordError(
                            f"Record {rid} changed since the scan ({', '.join(changed)}). "
                            "Re-run the scan and re-approve before consolidating.",
                            stale_ids=[rid],
                            field_name=changed[0],
                        )

            if surviving_fields:
                patch_fields = {
                    k: v
                    for k, v in surviving_fields.items()
                    if is_survivorship_eligible_field(k, lookup_field_meta(k, meta_map))
                }
                if patch_fields:
                    patch_url = f"{instance_url}/services/data/v60.0/sobjects/{canonical}/{master_record_id}"
                    pr = await self._guarded_write(
                        client=client,
                        org_id=str(active.org_id) if active else "",
                        method="PATCH",
                        url=patch_url,
                        headers=headers,
                        json_body=patch_fields,
                    )
                    if pr.status_code not in (200, 204):
                        raise MergeExecutionError(
                            f"Failed to update custom master record fields: HTTP {pr.status_code} {pr.text}",
                            remaining_victims=list(secondary_record_ids),
                        )

            # Reparent eligible non-cascade-delete child lookup records referencing secondary IDs
            child_rels = (desc_meta or {}).get("childRelationships", []) or []
            id_list = ",".join(f"'{vid}'" for vid in secondary_record_ids)
            if id_list:
                # Filter eligible non-cascade, non-auxiliary child relationships with NO arbitrary [:20] cap
                for cr in child_rels:
                    child_obj = str(cr.get("childSObject") or "")
                    field_name = str(cr.get("field") or "")
                    if not child_obj or not field_name or cr.get("deprecatedAndHidden"):
                        continue
                    if cr.get("cascadeDelete"):
                        # Never attempt blind reparenting on cascade-delete / master-detail children
                        continue
                    if any(child_obj.endswith(sfx) for sfx in AUXILIARY_UNSUPPORTED_SUFFIXES):
                        continue
                    if not SAFE_SOBJECT_RE.fullmatch(child_obj) or not SAFE_FIELD_RE.fullmatch(field_name):
                        continue

                    next_url: Optional[str] = (
                        f"{instance_url}/services/data/v60.0/query?q="
                        f"{quote(f'SELECT Id FROM {child_obj} WHERE {field_name} IN ({id_list})')}"
                    )
                    pages_seen = 0
                    while next_url and pages_seen < 50:
                        pages_seen += 1
                        qr = await client.get(next_url, headers=headers)
                        if qr.status_code != 200:
                            # Never proceed to DELETE duplicate records if ANY child relationship
                            # query fails (including HTTP 403 insufficient privileges).
                            raise MergeExecutionError(
                                f"Aborting duplicate deletion: failed querying child relationship "
                                f"{child_obj}.{field_name} (HTTP {qr.status_code}): {qr.text[:300]}",
                                remaining_victims=list(secondary_record_ids),
                                status_code=qr.status_code,
                            )
                        q_data = qr.json()
                        for child_rec in q_data.get("records", []):
                            cid = child_rec.get("Id")
                            if not cid or not SAFE_SF_ID_RE.fullmatch(str(cid)):
                                continue
                            up_url = f"{instance_url}/services/data/v60.0/sobjects/{child_obj}/{cid}"
                            ur = await self._guarded_write(
                                client=client,
                                org_id=str(active.org_id) if active else "",
                                method="PATCH",
                                url=up_url,
                                headers=headers,
                                json_body={field_name: master_record_id},
                            )
                            if ur.status_code in (200, 204):
                                reparented_count += 1
                            else:
                                raise MergeExecutionError(
                                    f"Aborting duplicate deletion: failed reparenting child {child_obj} ({cid}) "
                                    f"via {field_name} (HTTP {ur.status_code}): {ur.text}",
                                    remaining_victims=list(secondary_record_ids),
                                    status_code=ur.status_code,
                                )
                        if not q_data.get("done", True):
                            raw_next = q_data.get("nextRecordsUrl")
                            if isinstance(raw_next, str) and raw_next.startswith("/services/data/"):
                                next_url = f"{instance_url}{raw_next}"
                            else:
                                raise MergeExecutionError(
                                    f"Aborting duplicate deletion: incomplete child query response for "
                                    f"{child_obj}.{field_name} (done=false with invalid nextRecordsUrl {raw_next!r}).",
                                    remaining_victims=list(secondary_record_ids),
                                )
                        else:
                            next_url = None
                    if next_url is not None:
                        raise MergeExecutionError(
                            f"Aborting duplicate deletion: child relationship {child_obj}.{field_name} exceeded "
                            f"safe pagination limit during reparenting.",
                            remaining_victims=list(secondary_record_ids),
                        )

            for vid in secondary_record_ids:
                del_url = f"{instance_url}/services/data/v60.0/sobjects/{canonical}/{vid}"
                dr = await self._guarded_write(
                    client=client,
                    org_id=str(active.org_id) if active else "",
                    method="DELETE",
                    url=del_url,
                    headers=headers,
                )
                if dr.status_code not in (200, 204):
                    is_trans = dr.status_code in self.TRANSIENT_HTTP_CODES or any(
                        t in (dr.text or "") for t in self.TRANSIENT_SF_TOKENS
                    )
                    raise MergeExecutionError(
                        f"Failed to delete consolidated duplicate {vid}: HTTP {dr.status_code} {dr.text}",
                        merged_so_far=list(deleted_ids),
                        remaining_victims=[x for x in secondary_record_ids if x not in deleted_ids],
                        is_transient=is_trans,
                        is_uncertain=False,
                        status_code=dr.status_code,
                        code="PARTIAL_MERGE" if deleted_ids else "MERGE_FAILED",
                        rounds_completed=len(deleted_ids),
                    )
                deleted_ids.append(vid)

        self.record_service.clear_cache(canonical)
        duration_ms = int((time.time() - start_time) * 1000)
        return {
            "status": "SUCCESS",
            "sObjectType": canonical,
            "masterRecordId": master_record_id,
            "secondaryRecordIds": secondary_record_ids,
            "mergedRecordIds": deleted_ids,
            "unmergedRecordIds": [x for x in secondary_record_ids if x not in deleted_ids],
            "reparentedChildCount": reparented_count,
            "operationType": "CUSTOM_OBJECT_CONSOLIDATION",
            "source": "SALESFORCE_LIVE",
            "isMock": False,
            "durationMs": duration_ms,
            "executedAt": datetime.now(timezone.utc).isoformat(),
            "message": f"Custom object consolidation completed: {len(deleted_ids)} duplicate(s) consolidated into {master_record_id} ({reparented_count} child record(s) reparented).",
        }


salesforce_soap_merge_client = SalesforceSoapMergeClient()
