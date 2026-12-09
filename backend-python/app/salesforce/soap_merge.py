import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import quote
from xml.sax.saxutils import escape as xml_escape
import httpx
from app.matching.field_eligibility import (
    build_field_meta_map,
    is_survivorship_eligible_field,
    lookup_field_meta,
)
from app.matching.survivorship import FieldSurvivorshipEngine
from app.salesforce.domain_util import (
    SAFE_FIELD_RE,
    SAFE_SF_ID_RE,
    SAFE_SOBJECT_RE,
    validate_field_name,
    validate_sf_id,
    validate_sobject_name,
)
from app.salesforce.oauth import salesforce_oauth_service
from app.salesforce.record_service import (
    AUXILIARY_UNSUPPORTED_SUFFIXES,
    evaluate_object_capabilities,
    salesforce_record_service,
)
from app.salesforce.token_storage import oauth_token_storage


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
    ):
        super().__init__(message)
        self.merged_so_far = merged_so_far or []
        self.remaining_victims = remaining_victims or []
        self.is_transient = is_transient
        self.is_uncertain = is_uncertain
        self.status_code = status_code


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

        if canonical not in self.SUPPORTED_OBJECTS:
            caps = evaluate_object_capabilities(desc_meta) if desc_meta else {"mergeSupported": False}
            if not caps.get("mergeSupported"):
                raise ValueError(
                    caps.get("unsupportedReason")
                    or f"Object {canonical} does not support native merge or custom consolidation"
                )
            return await self._execute_custom_object_consolidation(
                canonical=canonical,
                master_record_id=master_record_id,
                secondary_record_ids=secondary_record_ids,
                surviving_fields=surviving_fields,
                desc_meta=desc_meta,
                instance_url=active.instance_url.rstrip("/"),
                token=token,
                start_time=start_time,
            )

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

        # 2. Salesforce SOAP merge allows merging up to 2 victim records per call.
        all_merged_ids: List[str] = []
        remaining_victims = list(secondary_record_ids)
        soap_endpoint = f"{clean_instance}/services/Soap/u/v60.0"
        chunks_executed = 0

        async with httpx.AsyncClient(timeout=45.0) as client:
            while remaining_victims:
                chunk = remaining_victims[:2]
                tail = remaining_victims[2:]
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
                    soap_res = await client.post(soap_endpoint, content=soap_xml.encode("utf-8"), headers=headers)
                except (httpx.ConnectError, httpx.ConnectTimeout) as conn_err:
                    raise MergeExecutionError(
                        f"Transient connection failure during SOAP merge: {conn_err}",
                        merged_so_far=list(all_merged_ids),
                        remaining_victims=chunk + tail,
                        is_transient=True,
                        is_uncertain=bool(all_merged_ids),
                    ) from conn_err
                except (httpx.ReadTimeout, httpx.RemoteProtocolError, httpx.ReadError) as io_err:
                    # Request may have reached Salesforce; state must be verified before retry!
                    raise MergeExecutionError(
                        f"Uncertain timeout/protocol error during SOAP merge: {io_err}",
                        merged_so_far=list(all_merged_ids),
                        remaining_victims=chunk + tail,
                        is_transient=True,
                        is_uncertain=True,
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
                        f"Salesforce Live Merge Failed: {err_msg}",
                        merged_so_far=list(all_merged_ids),
                        remaining_victims=chunk + tail,
                        is_transient=is_trans,
                        is_uncertain=bool(all_merged_ids),
                        status_code=soap_res.status_code,
                    )

                all_merged_ids.extend(chunk)
                remaining_victims = tail
                chunks_executed += 1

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
            "operationType": "SALESFORCE_SOAP_MERGE",
            "source": "SALESFORCE_LIVE",
            "isMock": False,
            "durationMs": duration_ms,
            "executedAt": datetime.now(timezone.utc).isoformat(),
            "message": f"Live Salesforce merge completed successfully. {len(all_merged_ids)} record(s) merged into master {master_record_id} across {chunks_executed} SOAP round(s)."
        }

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
    ) -> Dict[str, Any]:
        """Consolidates custom/non-native objects: PATCH surviving fields, reparent lookup children, DELETE victims."""
        meta_map = build_field_meta_map(desc_meta)
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        reparented_count = 0
        deleted_ids: List[str] = []

        async with httpx.AsyncClient(timeout=30.0) as client:
            if surviving_fields:
                patch_fields = {
                    k: v
                    for k, v in surviving_fields.items()
                    if is_survivorship_eligible_field(k, lookup_field_meta(k, meta_map))
                }
                if patch_fields:
                    patch_url = f"{instance_url}/services/data/v60.0/sobjects/{canonical}/{master_record_id}"
                    pr = await client.patch(patch_url, json=patch_fields, headers=headers)
                    if pr.status_code not in (200, 204):
                        raise MergeExecutionError(
                            f"Failed to update custom master record fields: HTTP {pr.status_code} {pr.text}",
                            remaining_victims=list(secondary_record_ids),
                        )

            # Reparent eligible non-cascade-delete child lookup records referencing secondary IDs
            canonical = validate_sobject_name(canonical)
            master_record_id = validate_sf_id(master_record_id, "masterRecordId")
            secondary_record_ids = [validate_sf_id(vid, "secondaryRecordIds[]") for vid in secondary_record_ids]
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
                            ur = await client.patch(up_url, json={field_name: master_record_id}, headers=headers)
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
                dr = await client.delete(del_url, headers=headers)
                if dr.status_code not in (200, 204):
                    raise MergeExecutionError(
                        f"Failed to delete consolidated duplicate {vid}: HTTP {dr.status_code} {dr.text}",
                        merged_so_far=list(deleted_ids),
                        remaining_victims=[x for x in secondary_record_ids if x not in deleted_ids],
                        status_code=dr.status_code,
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
            "reparentedChildCount": reparented_count,
            "operationType": "CUSTOM_OBJECT_CONSOLIDATION",
            "source": "SALESFORCE_LIVE",
            "isMock": False,
            "durationMs": duration_ms,
            "executedAt": datetime.now(timezone.utc).isoformat(),
            "message": f"Custom object consolidation completed: {len(deleted_ids)} duplicate(s) consolidated into {master_record_id} ({reparented_count} child record(s) reparented).",
        }


salesforce_soap_merge_client = SalesforceSoapMergeClient()
