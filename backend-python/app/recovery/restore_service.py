import secrets
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import quote
import httpx
from app.database.audit_store import persistent_audit_store
from app.matching.field_eligibility import (
    build_field_meta_map,
    is_survivorship_eligible_field,
    lookup_field_meta,
)
from app.matching.survivorship import FieldSurvivorshipEngine
from app.recovery.snapshot_service import snapshot_service
from app.salesforce.domain_util import SAFE_FIELD_RE, SAFE_SF_ID_RE, validate_sobject_name
from app.salesforce.oauth import salesforce_oauth_service
from app.salesforce.record_service import salesforce_record_service
from app.salesforce.token_storage import oauth_token_storage


def _is_empty_val(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, (bool, int, float)):
        return False
    return str(val).strip() == ""


def _norm_compare_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    return str(val).strip()


class DataRecoveryService:
    def __init__(self, snap_service=None, record_service=None, audit_store=None, token_storage=None, oauth_service=None):
        self.snapshot_service = snap_service or snapshot_service
        self.record_service = record_service or salesforce_record_service
        self.audit_store = audit_store or persistent_audit_store
        self.token_storage = token_storage or oauth_token_storage
        self.oauth_service = oauth_service or salesforce_oauth_service

    _SOQL_FIELD_CHUNK_SIZE = 40
    _SOQL_ID_CHUNK_SIZE = 50

    async def _fetch_live_records_by_ids(
        self,
        s_object_type: str,
        missing_ids: List[str],
        fields: List[str],
    ) -> Dict[str, Dict[str, Any]]:
        """
        Batch-fetches specific snapshot record IDs and ALL requested snapshot fields
        from Salesforce (chunking both fields and IDs to avoid URI limits and arbitrary
        field truncation). Raises RuntimeError on HTTP or transport failures instead of
        silently reporting live records as DELETED_OR_MERGED or CLEARED.
        """
        active = self.token_storage.get_active_authorization()
        if not active or not missing_ids:
            return {}
        if active.is_mock:
            return {}
        token = await self.oauth_service.ensure_valid_access_token(active.org_id)
        if not token:
            raise RuntimeError("Salesforce access token expired or unavailable while comparing snapshot records")

        canonical = validate_sobject_name(self.record_service.canonicalize_object(s_object_type))
        non_id_fields = list(dict.fromkeys(
            f for f in fields if f != "Id" and SAFE_FIELD_RE.fullmatch(str(f or ""))
        ))
        field_chunks = (
            [
                non_id_fields[j : j + self._SOQL_FIELD_CHUNK_SIZE]
                for j in range(0, len(non_id_fields), self._SOQL_FIELD_CHUNK_SIZE)
            ]
            if non_id_fields
            else [[]]
        )
        valid_ids = list(dict.fromkeys(
            str(rid).strip() for rid in missing_ids if SAFE_SF_ID_RE.fullmatch(str(rid or "").strip())
        ))
        if not valid_ids:
            return {}

        found: Dict[str, Dict[str, Any]] = {}
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        clean_instance = active.instance_url.rstrip("/")

        async with httpx.AsyncClient(timeout=30.0) as client:
            for i in range(0, len(valid_ids), self._SOQL_ID_CHUNK_SIZE):
                batch_ids = valid_ids[i : i + self._SOQL_ID_CHUNK_SIZE]
                id_clause = ",".join(f"'{rid}'" for rid in batch_ids)
                for f_chunk in field_chunks:
                    select_cols = ["Id"] + f_chunk
                    soql = f"SELECT {', '.join(select_cols)} FROM {canonical} WHERE Id IN ({id_clause})"
                    url: Optional[str] = f"{clean_instance}/services/data/v60.0/query?q={quote(soql)}"
                    while url:
                        resp = await client.get(url, headers=headers)
                        if resp.status_code != 200:
                            raise RuntimeError(
                                f"Failed to query live {canonical} records during snapshot comparison "
                                f"(HTTP {resp.status_code}): {resp.text[:300]}"
                            )
                        data = resp.json()
                        for rec in data.get("records", []):
                            rec.pop("attributes", None)
                            rid = rec.get("Id")
                            if rid:
                                existing = found.setdefault(rid, {"Id": rid})
                                existing.update(rec)
                        if not data.get("done", True):
                            raw_next = data.get("nextRecordsUrl")
                            if isinstance(raw_next, str) and raw_next.startswith("/services/data/"):
                                url = f"{clean_instance}{raw_next}"
                            else:
                                raise RuntimeError(
                                    f"Incomplete Salesforce query response for {canonical}: "
                                    f"done=false with invalid nextRecordsUrl ({raw_next!r})"
                                )
                        else:
                            url = None
        return found

    async def compare_snapshot_against_live(
        self,
        org_id: str,
        snapshot_id: str
    ) -> Dict[str, Any]:
        snap = self.snapshot_service.get_snapshot(org_id, snapshot_id)
        if not snap:
            raise KeyError(f"Snapshot {snapshot_id} not found")

        s_obj = snap.get("sObjectType", "Account")
        snap_records = snap.get("records", [])

        # Fail closed before comparing if a live org's OAuth token is expired/unavailable;
        # otherwise record_service.query_records() could return empty cache and falsely flag
        # live records as DELETED_OR_MERGED.
        active = self.record_service.token_storage.get_active_authorization()
        if not active or not active.org_id:
            raise RuntimeError("Salesforce organization is not connected; cannot verify live records.")
        if not active.is_mock:
            live_token = await self.record_service.oauth_service.ensure_valid_access_token()
            if not live_token:
                raise RuntimeError("Salesforce access token expired or unavailable; cannot verify live records.")

        describe_meta = None
        try:
            describe_meta = await self.record_service.describe_object(s_obj)
        except Exception:
            describe_meta = None
        meta_map = build_field_meta_map(describe_meta)
        field_labels = {
            f.get("name"): f.get("label", f.get("name"))
            for f in (describe_meta.get("fields", []) if isinstance(describe_meta, dict) else [])
            if f.get("name")
        }

        # Collect full union of snapshot fields (never drop fields beyond 80)
        snap_fields_raw: List[str] = list(snap.get("fields") or [])
        for sr in snap_records:
            if isinstance(sr, dict):
                for k in sr.keys():
                    if k != "attributes":
                        snap_fields_raw.append(k)
        snap_fields = list(dict.fromkeys(
            f for f in snap_fields_raw
            if f and (f in meta_map or not meta_map) and SAFE_FIELD_RE.fullmatch(str(f))
        ))

        # Fetch current live records (do not hard-cap below snapshot size)
        query_limit = max(200, min(len(snap_records), 2000))
        res = await self.record_service.query_records(s_obj, limit=query_limit, force_refresh=True)
        live_records_map = {r["Id"]: dict(r) for r in res.get("records", []) if isinstance(r, dict) and "Id" in r}

        # Batch-query any snapshot IDs outside the initial query window
        snap_ids = [sr.get("Id") for sr in snap_records if isinstance(sr, dict) and sr.get("Id")]
        missing_ids = [rid for rid in snap_ids if rid not in live_records_map]
        if missing_ids and (len(res.get("records", [])) >= query_limit or res.get("done") is False):
            extra = await self._fetch_live_records_by_ids(s_obj, missing_ids, snap_fields)
            live_records_map.update(extra)

        # Hydrate any snapshot fields omitted from the default query_records SELECT list
        present_ids = [rid for rid in snap_ids if rid in live_records_map]
        if present_ids and snap_fields:
            unfetched_fields = [
                f for f in snap_fields
                if f != "Id" and any(f not in live_records_map[rid] for rid in present_ids)
            ]
            if unfetched_fields:
                hydrated = await self._fetch_live_records_by_ids(s_obj, present_ids, unfetched_fields)
                for rid, h_rec in hydrated.items():
                    if rid in live_records_map:
                        live_records_map[rid].update(h_rec)

        diffs: List[Dict[str, Any]] = []
        records_with_diff = set()
        cleared_fields_count = 0

        for sr in snap_records:
            rid = sr.get("Id")
            if not rid:
                continue

            r_name = str(sr.get("Name") or rid)
            live_rec = live_records_map.get(rid)

            if not live_rec:
                records_with_diff.add(rid)
                diffs.append({
                    "recordId": rid,
                    "recordName": r_name,
                    "fieldName": "RECORD_STATUS",
                    "fieldLabel": "Record Status",
                    "snapshotValue": "ACTIVE",
                    "liveValue": "DELETED_OR_MERGED",
                    "currentValue": "DELETED_OR_MERGED",
                    "hasDrift": True,
                    "status": "MISSING_FROM_SALESFORCE",
                    "diffType": "MISSING_RECORD",
                    "canRestore": False,
                    "reason": "Record was deleted or merged in Salesforce and cannot be restored via REST PATCH.",
                })
                continue

            # Compare fields using describe metadata when available
            for f, snap_val in sr.items():
                if f == "attributes":
                    continue
                fmeta = lookup_field_meta(f, meta_map)
                if FieldSurvivorshipEngine.is_system_read_only(f, fmeta):
                    continue
                live_val = live_rec.get(f)

                s_str = _norm_compare_str(snap_val)
                l_str = _norm_compare_str(live_val)

                if s_str != l_str:
                    records_with_diff.add(rid)
                    snap_empty = _is_empty_val(snap_val)
                    live_empty = _is_empty_val(live_val)
                    if not snap_empty and live_empty:
                        diff_type = "CLEARED"
                        cleared_fields_count += 1
                    elif snap_empty and not live_empty:
                        diff_type = "POPULATED_NEW"
                    else:
                        diff_type = "MODIFIED"

                    can_restore = is_survivorship_eligible_field(f, fmeta)
                    reason = (
                        "Eligible updateable field — will restore authoritative snapshot value."
                        if can_restore
                        else "Field is read-only or not updateable in Salesforce schema."
                    )

                    diffs.append({
                        "recordId": rid,
                        "recordName": r_name,
                        "fieldName": f,
                        "fieldLabel": field_labels.get(f, f),
                        "snapshotValue": snap_val,
                        "liveValue": live_val,
                        "currentValue": live_val,
                        "hasDrift": True,
                        "status": "FIELD_DRIFT",
                        "diffType": diff_type,
                        "canRestore": can_restore,
                        "reason": reason,
                    })

        total_snap = len([sr for sr in snap_records if sr.get("Id")])
        diff_rec_count = len(records_with_diff)
        matching_count = max(0, total_snap - diff_rec_count)

        return {
            "snapshotId": snapshot_id,
            "sObjectType": s_obj,
            "totalSnapshotRecords": len(snap_records),
            "matchingRecords": matching_count,
            "recordsWithDifferences": diff_rec_count,
            "clearedFieldsCount": cleared_fields_count,
            "diffsCount": len(diffs),
            "diffs": diffs,
        }

    async def preview_recovery_plan(
        self,
        org_id: str,
        snapshot_id: str,
        selected_restorations: Optional[List[Dict[str, Any]]] = None,
        selected_record_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        snap = self.snapshot_service.get_snapshot(org_id, snapshot_id)
        if not snap:
            raise KeyError(f"Snapshot {snapshot_id} not found")

        s_obj = snap.get("sObjectType", "Account")
        snap_records = snap.get("records", [])
        snap_by_id = {r["Id"]: r for r in snap_records if isinstance(r, dict) and r.get("Id")}

        describe_meta = None
        try:
            describe_meta = await self.record_service.describe_object(s_obj)
        except Exception:
            describe_meta = None
        meta_map = build_field_meta_map(describe_meta)

        eligible: List[Dict[str, Any]] = []
        unsupported: List[Dict[str, Any]] = []

        if selected_restorations:
            for item in selected_restorations:
                if not isinstance(item, dict):
                    continue
                rid = str(item.get("recordId") or "").strip()
                field = str(item.get("fieldName") or "").strip()
                if not rid or not field:
                    unsupported.append({"recordId": rid, "fieldName": field, "reason": "Missing recordId or fieldName"})
                    continue
                snap_rec = snap_by_id.get(rid)
                if not snap_rec:
                    unsupported.append({"recordId": rid, "fieldName": field, "reason": "Record not present in snapshot"})
                    continue
                if field not in snap_rec:
                    unsupported.append({"recordId": rid, "fieldName": field, "reason": "Field not present in snapshot record"})
                    continue
                fmeta = lookup_field_meta(field, meta_map)
                if FieldSurvivorshipEngine.is_system_read_only(field, fmeta) or not is_survivorship_eligible_field(field, fmeta):
                    unsupported.append({"recordId": rid, "fieldName": field, "reason": "Field is read-only or system protected"})
                    continue
                eligible.append({
                    "recordId": rid,
                    "recordName": snap_rec.get("Name") or rid,
                    "fieldName": field,
                    "snapshotValue": snap_rec.get(field),
                    "willClearToNull": snap_rec.get(field) is None,
                })

        selected_ids = set(selected_record_ids or [])
        filtered_records = [r for r in snap_records if r.get("Id") in selected_ids] if selected_ids else snap_records

        return {
            "snapshotId": snapshot_id,
            "sObjectType": s_obj,
            "eligibleRestorations": eligible,
            "unsupportedRestorations": unsupported,
            "plannedRestorationsCount": len(eligible) if selected_restorations else len(filtered_records),
            "records": filtered_records,
        }

    async def execute_recovery_plan(
        self,
        org_id: str,
        snapshot_id: str,
        selected_restorations: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        active = self.token_storage.get_active_authorization()
        if not active:
            raise PermissionError("NOT_CONNECTED: Salesforce organization is not connected")
        if active.is_mock:
            raise PermissionError("MOCK_ORG_FORBIDDEN: Recovery PATCH updates cannot be executed against mock org fixtures")

        if not selected_restorations or not any(isinstance(it, dict) for it in selected_restorations):
            raise ValueError("selectedRestorations must contain at least one field restoration request.")

        snap = self.snapshot_service.get_snapshot(org_id, snapshot_id)
        if not snap:
            raise KeyError(f"Snapshot {snapshot_id} not found")

        s_obj = snap.get("sObjectType", "Account")
        snap_records = snap.get("records", [])
        snap_by_id = {r["Id"]: r for r in snap_records if isinstance(r, dict) and r.get("Id")}

        describe_meta = None
        try:
            describe_meta = await self.record_service.describe_object(s_obj)
        except Exception:
            describe_meta = None
        meta_map = build_field_meta_map(describe_meta)

        # CRITICAL DATA-INTEGRITY & SECURITY FIX:
        # Always look up authoritative snapshot values from disk — NEVER trust client-supplied snapshotValue
        # (and protect against wiping fields to null when UI omits snapshotValue).
        records_to_patch: Dict[str, Dict[str, Any]] = {}
        failed_items: List[Dict[str, Any]] = []

        for item in selected_restorations:
            if not isinstance(item, dict):
                continue
            rid = str(item.get("recordId") or "").strip()
            field = str(item.get("fieldName") or "").strip()
            if not rid or not field:
                failed_items.append({"recordId": rid, "fieldName": field, "error": "Missing recordId or fieldName"})
                continue
            if not SAFE_SF_ID_RE.fullmatch(rid):
                failed_items.append({"recordId": rid, "fieldName": field, "error": f"Invalid Salesforce record ID: {rid}"})
                continue
            snap_rec = snap_by_id.get(rid)
            if not snap_rec:
                failed_items.append({"recordId": rid, "fieldName": field, "error": f"Record {rid} not found in snapshot {snapshot_id}"})
                continue
            if field not in snap_rec:
                failed_items.append({"recordId": rid, "fieldName": field, "error": f"Field {field} not stored in snapshot record {rid}"})
                continue
            fmeta = lookup_field_meta(field, meta_map)
            if FieldSurvivorshipEngine.is_system_read_only(field, fmeta) or not is_survivorship_eligible_field(field, fmeta):
                failed_items.append({"recordId": rid, "fieldName": field, "error": f"Field {field} is read-only or ineligible for restoration"})
                continue
            records_to_patch.setdefault(rid, {})[field] = snap_rec[field]

        t0 = time.time()
        tx_id = f"TX-RESTORE-{secrets.token_hex(6).upper()}"
        restored_records: List[str] = []
        restored_fields_count = 0
        audit_field_changes: List[Dict[str, Any]] = []

        for rid, fields in records_to_patch.items():
            # Always force_refresh live pre-restore values so audit oldValue is accurate
            live_before: Dict[str, Any] = {}
            try:
                fetched = await self.record_service.get_record(s_obj, rid, force_refresh=True)
                if isinstance(fetched, dict):
                    live_before = fetched
            except Exception:
                live_before = {}

            try:
                success = await self.record_service.update_record(s_obj, rid, fields)
                if success:
                    restored_records.append(rid)
                    restored_fields_count += len(fields)
                    for fn, new_val in fields.items():
                        audit_field_changes.append({
                            "fieldName": fn,
                            "sourceRecordId": rid,
                            "oldValue": live_before.get(fn),
                            "newValue": new_val,
                            "isOverride": False,
                        })
                else:
                    failed_items.append({"recordId": rid, "fields": list(fields.keys()), "error": "Salesforce update returned unsuccessful"})
            except Exception as exc:
                failed_items.append({"recordId": rid, "fields": list(fields.keys()), "error": str(exc)})

        duration_ms = int((time.time() - t0) * 1000)
        if restored_records and failed_items:
            overall_status = "PARTIALLY_COMPLETED"
        elif restored_records:
            overall_status = "SUCCESS"
        else:
            overall_status = "FAILED"

        audit_logged = False
        if restored_records or failed_items:
            try:
                self.audit_store.record_transaction({
                    "transactionId": tx_id,
                    "orgId": org_id,
                    "sObjectType": s_obj,
                    "masterRecordId": restored_records[0] if restored_records else (failed_items[0].get("recordId") or "NONE"),
                    "duplicateRecordIds": restored_records[1:] if len(restored_records) > 1 else [],
                    "status": overall_status,
                    "source": "SALESFORCE_LIVE",
                    "isMock": False,
                    "operationType": "SNAPSHOT_RESTORE",
                    "errorMessage": "; ".join(f.get("error", "") for f in failed_items[:5]) if failed_items else None,
                    "durationMs": duration_ms,
                    "fieldChanges": audit_field_changes,
                })
                audit_logged = True
            except Exception:
                audit_logged = False

        succeeded = overall_status in ("SUCCESS", "PARTIALLY_COMPLETED")
        return {
            "success": succeeded,
            "status": overall_status,
            "transactionId": tx_id,
            "auditLogged": audit_logged,
            "snapshotId": snapshot_id,
            "sObjectType": s_obj,
            "restoredRecordsCount": len(restored_records),
            "recordsRestoredCount": len(restored_records),
            "restoredFieldsCount": restored_fields_count,
            "restoredRecordIds": restored_records,
            "failedCount": len(failed_items),
            "failedItems": failed_items,
            "executedAt": datetime.now(timezone.utc).isoformat(),
            "message": (
                f"Restored {restored_fields_count} field(s) across {len(restored_records)} record(s) from snapshot {snapshot_id}"
                + (f" ({len(failed_items)} item(s) failed)" if failed_items else "")
            ),
        }


data_recovery_service = DataRecoveryService()
