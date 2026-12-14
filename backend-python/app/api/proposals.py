import hashlib
import secrets
import time
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from app.api.duplicates import _ensure_object_scanned
from app.database.audit_store import persistent_audit_store
from app.execution.dev_testing import dev_testing_manager
from app.execution.proposal_engine import ExecutionProposal, ProposalStatus, proposal_engine
from app.matching.field_eligibility import (
    build_field_meta_map,
    is_survivorship_eligible_field,
    lookup_field_meta,
)
from app.matching.survivorship import FieldSurvivorshipEngine
from app.quality.rules import DataQualityEngine
from app.salesforce.oauth import salesforce_oauth_service
from app.salesforce.record_service import evaluate_object_capabilities, salesforce_record_service
from app.salesforce.soap_merge import (
    SOAP_MAX_VICTIMS_PER_CALL,
    CascadeDeleteBlockedError,
    MergeExecutionError,
    SalesforceSoapMergeClient,
    StaleRecordError,
    salesforce_soap_merge_client,
)
from app.salesforce.token_storage import oauth_token_storage

router = APIRouter(tags=["Proposals & Execution"])


def is_production_org(authorization: Any) -> bool:
    """
    True when the connected org is a real Production (non-sandbox, non-developer) org.
    Fails closed: an unknown environment is treated as Production so live merges require CONFIRM.
    """
    if authorization is None:
        return False
    environment = str(getattr(authorization, "environment", "") or "").strip().upper()
    if environment == "SANDBOX":
        return False
    if environment == "DEVELOPER":
        return False
    return True


def requires_typed_production_confirmation(authorization: Any) -> bool:
    """Live writes to Production require the operator to type the literal string CONFIRM."""
    return is_production_org(authorization)


def _production_confirmation_error(authorization: Any = None) -> JSONResponse:
    """409-style refusal body that the side panel renders verbatim (org identity + what to type)."""
    org_id = str(getattr(authorization, "org_id", "") or "") if authorization is not None else ""
    environment = str(getattr(authorization, "environment", "") or "") if authorization is not None else ""
    if not environment:
        environment = "PRODUCTION"
    return JSONResponse(
        status_code=403,
        content={
            "error": (
                "PRODUCTION_CONFIRMATION_REQUIRED: the connected org is Production "
                f"({org_id or 'unknown org'}). Type CONFIRM to authorize this live write."
            ),
            "code": "PRODUCTION_CONFIRMATION_REQUIRED",
            "requiresTypedConfirmation": "CONFIRM",
            "orgId": org_id or None,
            "orgEnvironment": environment,
            "isProduction": True,
        },
    )


class ApproveRejectPayload(BaseModel):
    userNotes: Optional[str] = None
    approvalNotes: Optional[str] = None
    approvedBy: Optional[str] = None
    reason: Optional[str] = None


class ExecutePayload(BaseModel):
    userConfirmed: Any = False


class MergeResolutionPayload(BaseModel):
    sObjectType: Optional[str] = "Account"
    clusterId: Optional[str] = None
    masterRecordId: Optional[str] = None
    secondaryRecordIds: Optional[List[str]] = None
    userOverrides: Optional[Dict[str, Any]] = None


@router.get("/api/proposals/summary")
async def get_proposals_summary(source: Optional[str] = Query(None)):
    return proposal_engine.get_summary(source)


@router.post("/api/proposals/generate")
async def generate_proposals_endpoint(
    s_object_type: str = Query("Account", alias="sObjectType"),
    source: Optional[str] = Query(None)
):
    if not oauth_token_storage.get_active_authorization():
        return JSONResponse(status_code=401, content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"})
    scanned = await _ensure_object_scanned(s_object_type)
    clusters = scanned.get("clusters", [])
    describe_meta = None
    try:
        describe_meta = await salesforce_record_service.describe_object(s_object_type)
    except Exception:
        describe_meta = None
    generated = proposal_engine.generate_proposals_from_clusters(
        s_object_type, clusters, describe_meta=describe_meta
    )
    return {
        "generatedCount": len(generated),
        "message": f"Generated {len(generated)} proposal(s) for {s_object_type}"
    }


@router.get("/api/proposals")
async def list_proposals_endpoint(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200, alias="pageSize"),
    status: Optional[str] = Query(None),
    s_object_type: Optional[str] = Query(None, alias="sObjectType")
):
    return proposal_engine.list_proposals(page, page_size, status, s_object_type)


@router.get("/api/proposals/{proposal_id}")
async def get_proposal_detail(proposal_id: str):
    prop = proposal_engine.get_proposal(proposal_id)
    if prop:
        return prop.to_dict()
    return JSONResponse(status_code=404, content={"error": f"Proposal {proposal_id} not found"})


@router.post("/api/proposals/{proposal_id}/approve")
async def approve_proposal_endpoint(proposal_id: str, payload: Optional[ApproveRejectPayload] = Body(None)):
    if not oauth_token_storage.get_active_authorization():
        return JSONResponse(status_code=401, content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"})
    try:
        notes = (payload.userNotes or payload.approvalNotes) if payload else None
        approved_by = payload.approvedBy if payload else None
        prop = proposal_engine.approve_proposal(proposal_id, notes, approved_by=approved_by)
        return {"status": "APPROVED", "proposalId": proposal_id, "proposal": prop.to_dict()}
    except KeyError:
        return JSONResponse(status_code=404, content={"error": f"Proposal {proposal_id} not found"})
    except ValueError as ve:
        return JSONResponse(status_code=409, content={"error": str(ve), "code": "PROPOSAL_ALREADY_EXECUTED"})


@router.post("/api/proposals/{proposal_id}/reject")
@router.post("/api/proposals/{proposal_id}/cancel")
async def reject_proposal_endpoint(proposal_id: str, payload: Optional[ApproveRejectPayload] = Body(None)):
    if not oauth_token_storage.get_active_authorization():
        return JSONResponse(status_code=401, content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"})
    try:
        reason = (payload.reason or payload.userNotes) if payload else None
        prop = proposal_engine.reject_proposal(proposal_id, reason)
        return {"status": "REJECTED", "proposalId": proposal_id, "proposal": prop.to_dict()}
    except KeyError:
        return JSONResponse(status_code=404, content={"error": f"Proposal {proposal_id} not found"})


@router.post("/api/proposals/{proposal_id}/preflight")
async def preflight_proposal_endpoint(proposal_id: str):
    if not oauth_token_storage.get_active_authorization():
        return JSONResponse(status_code=401, content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"})
    try:
        return proposal_engine.preflight_proposal(proposal_id)
    except KeyError:
        return JSONResponse(status_code=404, content={"error": f"Proposal {proposal_id} not found"})


@router.post("/api/proposals/{proposal_id}/execute")
async def execute_proposal_endpoint(proposal_id: str, payload: Optional[ExecutePayload] = Body(None)):
    confirmed = payload.userConfirmed if payload is not None else False
    if confirmed is not True:
        return JSONResponse(
            status_code=403,
            content={
                "error": "APPROVAL_REQUIRED: Explicit user confirmation (userConfirmed=true) is required to execute a proposal.",
                "code": "APPROVAL_REQUIRED",
            },
        )
    try:
        res = await proposal_engine.execute_proposal(proposal_id, user_confirmed=True)
        return {
            "status": "EXECUTED",
            "proposalId": proposal_id,
            "transactionId": res.get("transactionId"),
            "durationMs": res.get("durationMs", 150),
            "result": res
        }
    except KeyError:
        return JSONResponse(status_code=404, content={"error": f"Proposal {proposal_id} not found"})
    except PermissionError as pe:
        msg = str(pe)
        if "NOT_CONNECTED" in msg:
            return JSONResponse(status_code=401, content={"error": msg, "code": "NOT_CONNECTED"})
        if "MOCK_ORG_FORBIDDEN" in msg:
            return JSONResponse(status_code=403, content={"error": msg, "code": "MOCK_ORG_FORBIDDEN"})
        if "CROSS_ORG_PROPOSAL" in msg:
            return JSONResponse(status_code=403, content={"error": msg, "code": "CROSS_ORG_PROPOSAL"})
        return JSONResponse(status_code=403, content={"error": msg, "code": "APPROVAL_REQUIRED"})
    except ValueError as ve:
        msg = str(ve)
        status = 409 if "ALREADY_EXECUT" in msg else 400
        return JSONResponse(status_code=status, content={"error": msg})
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


_INVALID_SCAN_STATUSES = frozenset({"FAILED", "CANCELLED", "CANCELED", "EXPIRED", "ERROR"})


async def resolve_verified_cluster(
    s_object_type: str,
    cluster_id: str,
    scan_id: Optional[str],
    active_org_id: Optional[str],
) -> tuple[Optional[Dict[str, Any]], Optional[JSONResponse]]:
    """
    Authoritatively resolves a duplicate cluster for the active Salesforce org.
    - Fails closed when no org is active (HTTP 401).
    - When scan_id is provided, resolves STRICTLY from that exact scan job owned by active_org_id,
      checking matching sObjectType and non-failed/non-cancelled status (never falls back to another scan).
    - When scan_id is omitted, resolves strictly from the active org's scanned cluster list.
    - NEVER silently substitutes clusters[0].
    """
    if not active_org_id:
        return None, JSONResponse(
            status_code=401,
            content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"},
        )

    clean_cid = (cluster_id or "").strip()
    if not clean_cid:
        return None, JSONResponse(
            status_code=400,
            content={
                "error": "Explicit clusterId selection is required. Refusing to default to another cluster.",
                "code": "CLUSTER_ID_REQUIRED",
            },
        )

    canonical = salesforce_record_service.canonicalize_object(s_object_type or "Account")

    if scan_id:
        from app.scanning.job_manager import scan_job_manager
        scan_job = scan_job_manager.get_job(scan_id)
        if not scan_job or scan_job.get("orgId") != active_org_id:
            return None, JSONResponse(
                status_code=404,
                content={
                    "error": f"Scan job '{scan_id}' was not found for the active Salesforce org.",
                    "code": "SCAN_JOB_NOT_FOUND",
                    "scanId": scan_id,
                },
            )
        job_sobj = scan_job.get("sObjectType")
        if job_sobj and salesforce_record_service.canonicalize_object(str(job_sobj)) != canonical:
            return None, JSONResponse(
                status_code=400,
                content={
                    "error": f"Scan job '{scan_id}' is for {job_sobj}, not {canonical}.",
                    "code": "SCAN_OBJECT_MISMATCH",
                    "scanId": scan_id,
                    "sObjectType": canonical,
                },
            )
        job_status = str(scan_job.get("status") or "").strip().upper()
        if job_status in _INVALID_SCAN_STATUSES:
            return None, JSONResponse(
                status_code=409,
                content={
                    "error": f"Scan job '{scan_id}' is stale or invalid (status={job_status}). Please run a fresh scan.",
                    "code": "STALE_SCAN_JOB",
                    "scanId": scan_id,
                },
            )
        matched = scan_job_manager.get_cluster(scan_id, clean_cid)
        if not matched:
            return None, JSONResponse(
                status_code=404,
                content={
                    "error": f"Duplicate cluster '{clean_cid}' was not found in scan job '{scan_id}'.",
                    "code": "CLUSTER_NOT_FOUND",
                    "clusterId": clean_cid,
                    "scanId": scan_id,
                    "sObjectType": canonical,
                },
            )
        return matched, None

    scanned = await _ensure_object_scanned(canonical)
    clusters = scanned.get("clusters", [])
    matched_cluster = next((c for c in clusters if c.get("clusterId") == clean_cid), None)
    if not matched_cluster:
        return None, JSONResponse(
            status_code=404,
            content={
                "error": f"Duplicate cluster '{clean_cid}' was not found for {canonical}. Please re-run the scan and select a valid cluster.",
                "code": "CLUSTER_NOT_FOUND",
                "clusterId": clean_cid,
                "sObjectType": canonical,
            },
        )
    return matched_cluster, None


def validate_cluster_membership(
    cluster: Dict[str, Any],
    cluster_id: str,
    master_id: str,
    victim_ids: List[str],
) -> Optional[JSONResponse]:
    """Ensures masterRecordId and every secondaryRecordId belong to the exact resolved cluster."""
    records = cluster.get("records") or []
    valid_ids = {str(r.get("Id")).strip() for r in records if isinstance(r, dict) and r.get("Id")}
    if len(valid_ids) < 2:
        return JSONResponse(
            status_code=400,
            content={
                "error": f"Duplicate cluster '{cluster_id}' does not contain at least 2 records to merge.",
                "code": "INSUFFICIENT_CLUSTER_RECORDS",
            },
        )
    if master_id not in valid_ids:
        return JSONResponse(
            status_code=400,
            content={
                "error": f"masterRecordId '{master_id}' does not belong to duplicate cluster '{cluster_id}'.",
                "code": "INVALID_MASTER_RECORD",
            },
        )
    invalid_secondaries = [vid for vid in victim_ids if vid not in valid_ids]
    if invalid_secondaries:
        return JSONResponse(
            status_code=400,
            content={
                "error": f"secondaryRecordIds {invalid_secondaries} do not belong to cluster '{cluster_id}'.",
                "code": "INVALID_SECONDARY_RECORDS",
            },
        )
    return None


def _apply_field_survivorship_rule(
    field_name: str,
    rule_name: str,
    master_rec: Dict[str, Any],
    candidate_records: List[Dict[str, Any]],
    default_value: Any,
) -> tuple[Any, Optional[str], str]:
    """Computes surviving value for a single eligible field under an explicit UI rule."""
    normalized = str(rule_name or "").strip().upper()
    master_val = master_rec.get(field_name)
    master_id = master_rec.get("Id")

    if normalized in ("MASTER_PRIORITY", "KEEP_MASTER", "KEEP_MASTER_VALUE"):
        return master_val, master_id, normalized

    if normalized in ("LONGEST_VALUE", "LONGEST", "MOST_COMPLETE"):
        best_val = master_val
        best_src = master_id
        best_len = len(str(master_val).strip()) if FieldSurvivorshipEngine.is_valid_populated_value(master_val) else -1
        for rec in candidate_records:
            rv = rec.get(field_name)
            if FieldSurvivorshipEngine.is_valid_populated_value(rv):
                rlen = len(str(rv).strip())
                if rlen > best_len:
                    best_val = rv
                    best_src = rec.get("Id")
                    best_len = rlen
        return best_val, best_src, normalized

    if normalized in ("MOST_RECENT", "NEWEST", "LAST_MODIFIED"):
        best_rec = None
        best_ts = ""
        for rec in candidate_records:
            rv = rec.get(field_name)
            if FieldSurvivorshipEngine.is_valid_populated_value(rv):
                ts = str(rec.get("LastModifiedDate") or "")
                if best_rec is None or ts > best_ts:
                    best_rec = rec
                    best_ts = ts
        if best_rec is not None:
            return best_rec.get(field_name), best_rec.get("Id"), normalized
        return master_val, master_id, normalized

    if normalized in ("USE_SECONDARY", "SECONDARY_PRIORITY"):
        for rec in candidate_records:
            if rec.get("Id") != master_id:
                rv = rec.get(field_name)
                if FieldSurvivorshipEngine.is_valid_populated_value(rv):
                    return rv, rec.get("Id"), normalized
        return master_val, master_id, normalized

    return default_value, master_id, normalized or "USE_NON_EMPTY_VALUE"


# Resolution endpoints for Merge Safety Preview Wizard
@router.post("/api/resolution/merge-proposal")
async def resolution_merge_proposal(
    request: Request,
    s_object_type: Optional[str] = Query("Account", alias="sObjectType"),
    query_cluster_id: Optional[str] = Query(None, alias="clusterId"),
    query_master_id: Optional[str] = Query(None, alias="masterRecordId"),
    query_scan_id: Optional[str] = Query(None, alias="scanId"),
):
    body: Dict[str, Any] = {}
    try:
        parsed = await request.json()
        if isinstance(parsed, dict):
            body = parsed
    except Exception:
        pass

    s_obj = body.get("sObjectType") or s_object_type or "Account"
    raw_cluster_id = body.get("clusterId") if body.get("clusterId") not in (None, "") else query_cluster_id
    cluster_id = str(raw_cluster_id).strip() if raw_cluster_id is not None else ""
    raw_master_id = body.get("masterRecordId") if body.get("masterRecordId") not in (None, "") else query_master_id
    master_id = str(raw_master_id).strip() if raw_master_id is not None else None
    raw_scan_id = body.get("scanId") if body.get("scanId") not in (None, "") else query_scan_id
    scan_id = str(raw_scan_id).strip() if raw_scan_id is not None else None
    requested_secondary_ids = body.get("secondaryRecordIds")
    survivorship_rules = body.get("survivorshipRules") if isinstance(body.get("survivorshipRules"), dict) else {}
    user_overrides = body.get("userOverrides") if isinstance(body.get("userOverrides"), dict) else {}

    # Strict merge safety requirement: NEVER silently substitute clusters[0] when clusterId is missing
    if not cluster_id:
        return JSONResponse(
            status_code=400,
            content={
                "error": "Explicit clusterId selection is required to preview a merge proposal. Refusing to default to another cluster.",
                "code": "CLUSTER_ID_REQUIRED",
            },
        )

    active_auth = oauth_token_storage.get_active_authorization()
    active_org_id = active_auth.org_id if active_auth else None

    matched_cluster, err_resp = await resolve_verified_cluster(s_obj, cluster_id, scan_id, active_org_id)
    if err_resp is not None:
        return err_resp

    records = matched_cluster.get("records", [])
    if len(records) < 2:
        return JSONResponse(
            status_code=400,
            content={
                "error": f"Duplicate cluster '{cluster_id}' does not contain at least 2 records to merge.",
                "code": "INSUFFICIENT_CLUSTER_RECORDS",
            },
        )

    valid_record_ids = {r.get("Id") for r in records if r.get("Id")}
    if master_id and master_id not in valid_record_ids:
        return JSONResponse(
            status_code=400,
            content={
                "error": f"masterRecordId '{master_id}' does not belong to duplicate cluster '{cluster_id}'.",
                "code": "INVALID_MASTER_RECORD",
            },
        )

    effective_master = master_id or matched_cluster.get("suggestedMasterId") or records[0].get("Id")

    if isinstance(requested_secondary_ids, list) and len(requested_secondary_ids) > 0:
        cleaned_secondaries = [str(x).strip() for x in requested_secondary_ids if x and str(x).strip()]
        invalid_secondaries = [x for x in cleaned_secondaries if x not in valid_record_ids]
        if invalid_secondaries:
            return JSONResponse(
                status_code=400,
                content={
                    "error": f"secondaryRecordIds {invalid_secondaries} do not belong to cluster '{cluster_id}'.",
                    "code": "INVALID_SECONDARY_RECORDS",
                },
            )
        victims = list(dict.fromkeys(x for x in cleaned_secondaries if x != effective_master))
        if not victims:
            return JSONResponse(
                status_code=400,
                content={
                    "error": "At least one secondary duplicate record distinct from masterRecordId must be selected.",
                    "code": "INVALID_SECONDARY_RECORDS",
                },
            )
    else:
        victims = [r.get("Id") for r in records if r.get("Id") and r.get("Id") != effective_master]

    selected_id_set = {effective_master, *victims}
    selected_records = [r for r in records if r.get("Id") in selected_id_set]

    describe_meta = None
    try:
        describe_meta = await salesforce_record_service.describe_object(s_obj)
    except Exception:
        describe_meta = None
    meta_map = build_field_meta_map(describe_meta)

    plan = FieldSurvivorshipEngine.build_survivorship_plan(
        selected_records, effective_master, user_overrides, describe_meta=describe_meta
    )

    master_rec = next((r for r in selected_records if r.get("Id") == effective_master), selected_records[0])

    # Apply explicit per-field survivorshipRules (without overwriting explicit userOverrides)
    applied_strategies: Dict[str, str] = {}
    if survivorship_rules:
        changes_by_field = {fc["fieldName"]: fc for fc in plan["fieldChanges"] if fc.get("fieldName")}
        for fk, rule_name in survivorship_rules.items():
            if fk in user_overrides:
                applied_strategies[fk] = "USER_OVERRIDE"
                continue
            fmeta = lookup_field_meta(fk, meta_map)
            if FieldSurvivorshipEngine.is_system_read_only(fk, fmeta):
                continue
            new_val, src_id, strat_label = _apply_field_survivorship_rule(
                fk, rule_name, master_rec, selected_records, plan["survivingFields"].get(fk, master_rec.get(fk))
            )
            plan["survivingFields"][fk] = new_val
            applied_strategies[fk] = strat_label
            m_val = master_rec.get(fk)
            if new_val != m_val:
                changes_by_field[fk] = {
                    "fieldName": fk,
                    "oldValue": m_val,
                    "newValue": new_val,
                    "sourceRecordId": src_id or effective_master,
                    "isOverride": False,
                }
            else:
                changes_by_field.pop(fk, None)
        plan["fieldChanges"] = list(changes_by_field.values())

    # Build fieldDiffs list with accurate describe-based read-only/system markers for UI wizard
    all_keys = sorted({k for r in records for k in r.keys()} - {"attributes", "isMerged", "mergedIntoId", "mergedAt"})
    field_diffs = []
    for fk in all_keys:
        fmeta = lookup_field_meta(fk, meta_map)
        is_ro = FieldSurvivorshipEngine.is_system_read_only(fk, fmeta)
        m_val = master_rec.get(fk)
        candidates = {r.get("Id"): r.get(fk) for r in records if r.get("Id")}
        distinct_vals = {str(v).strip() for v in candidates.values() if v is not None and str(v).strip() != ""}
        strat = "SYSTEM_PROTECTED" if is_ro else (
            "USER_OVERRIDE" if fk in user_overrides else applied_strategies.get(fk, "USE_NON_EMPTY_VALUE")
        )
        field_diffs.append({
            "fieldName": fk,
            "isReadOnly": is_ro,
            "hasConflict": len(distinct_vals) > 1,
            "masterValue": m_val,
            "survivingValue": plan["survivingFields"].get(fk, m_val),
            "candidateValues": candidates,
            "strategyApplied": strat,
        })

    caps = evaluate_object_capabilities(describe_meta) if describe_meta else {"mergeStrategy": "NATIVE_SOAP" if s_obj in ("Account", "Contact", "Lead") else "CUSTOM_CONSOLIDATION"}
    related_summaries = await salesforce_soap_merge_client.analyze_child_impact(s_obj, effective_master, victims)
    is_native_strategy = caps.get("mergeStrategy") == "NATIVE_SOAP"

    rec_name_map = {}
    for rec in records:
        rid = rec.get("Id")
        if rid:
            nm = rec.get("Name") or f"{rec.get('FirstName', '')} {rec.get('LastName', '')}".strip() or rec.get("Company") or rid
            rec_name_map[rid] = nm

    related_impacts = []
    for rel_sum in related_summaries:
        for sample in rel_sum.get("sampleRecords", []) or []:
            orig_pid = sample.get("originalParentId")
            related_impacts.append({
                **sample,
                "originalParentName": rec_name_map.get(orig_pid, orig_pid or "Record to Merge"),
            })

    recommended_id, _, master_reasons, candidate_scores = FieldSurvivorshipEngine.select_suggested_master_detailed(
        records, describe_meta=describe_meta, s_object_type=s_obj
    )
    field_labels = {
        f.get("name"): f.get("label", f.get("name"))
        for f in (describe_meta.get("fields", []) if isinstance(describe_meta, dict) else [])
        if f.get("name")
    }

    canonical_obj = salesforce_record_service.canonicalize_object(s_obj)
    org_suffix = f"-{active_org_id[:8]}" if active_org_id else ""
    base_prop_id = f"PROP-MERGE-{canonical_obj}{org_suffix}-{matched_cluster.get('clusterId')}"
    existing_prop = proposal_engine.proposals.get(base_prop_id)
    # Never overwrite an APPROVED, EXECUTING, EXECUTED, or differently-scanned proposal in place
    if existing_prop and (
        existing_prop.status in (ProposalStatus.APPROVED, ProposalStatus.EXECUTING, ProposalStatus.EXECUTED)
        or (existing_prop.scan_id or None) != (scan_id or None)
    ):
        prop_id = f"{base_prop_id}-{secrets.token_hex(4)}"
    else:
        prop_id = base_prop_id

    prop = ExecutionProposal(
        proposal_id=prop_id,
        org_id=active_org_id,
        scan_id=scan_id,
        s_object_type=canonical_obj,
        proposal_type="MERGE",
        cluster_id=matched_cluster.get("clusterId"),
        master_record_id=effective_master,
        secondary_record_ids=victims,
        confidence_score=matched_cluster.get("confidenceScore", 90),
        risk_level="LOW" if matched_cluster.get("confidenceScore", 90) >= 90 else "MEDIUM",
        surviving_fields=plan["survivingFields"],
        field_changes=plan["fieldChanges"]
    )
    prop.user_overrides = {
        k: v for k, v in user_overrides.items()
        if is_survivorship_eligible_field(k, lookup_field_meta(k, meta_map))
    }
    # B-2: snapshot the exact preview values used to build this plan. Execution verifies these
    # against Salesforce and reuses them (never silently re-derives).
    prop.preview_values = {
        r.get("Id"): {k: v for k, v in r.items() if k != "attributes"}
        for r in records if r.get("Id")
    }
    prop.expected_original_values = {
        rid: dict(vals) for rid, vals in prop.preview_values.items()
    }
    prop.requires_production_confirmation = requires_typed_production_confirmation(active_auth)
    proposal_engine.proposals[prop_id] = prop

    res_dict = prop.to_dict()
    res_dict["transactionId"] = res_dict.get("proposalId")
    res_dict["source"] = "SALESFORCE_LIVE" if (active_auth and not active_auth.is_mock) else "MOCK"
    res_dict["records"] = [
        {
            "id": r.get("Id"),
            "name": rec_name_map.get(r.get("Id"), r.get("Id")),
            "fields": r,
        }
        for r in records
        if r.get("Id")
    ]
    res_dict["masterRecordName"] = rec_name_map.get(effective_master, effective_master)
    res_dict["objectLabel"] = (describe_meta.get("label") if isinstance(describe_meta, dict) else None) or s_obj
    res_dict["instanceUrl"] = active_auth.instance_url if (active_auth and not active_auth.is_mock) else None
    res_dict["recommendedMasterId"] = recommended_id
    res_dict["masterSelectionReasons"] = master_reasons
    res_dict["candidateMasterScores"] = candidate_scores
    res_dict["fieldLabels"] = field_labels
    res_dict["fieldDiffs"] = field_diffs
    res_dict["relatedObjectsSummary"] = related_summaries
    res_dict["relatedObjectSummaries"] = related_summaries
    res_dict["relatedRecordImpacts"] = related_impacts
    res_dict["mergeStrategy"] = caps.get("mergeStrategy", "NATIVE_SOAP")
    res_dict["orgId"] = active_org_id
    res_dict["orgEnvironment"] = active_auth.environment if active_auth else None
    res_dict["isProduction"] = is_production_org(active_auth)
    res_dict["requiresProductionConfirmation"] = requires_typed_production_confirmation(active_auth)
    res_dict["safetyNotice"] = (
        "Native Salesforce CRM merge transfers supported Opportunities, Cases, Contacts, and Tasks "
        "to the kept record and moves merged records to the Recycle Bin."
        if is_native_strategy
        else "Custom object consolidation updates selected fields on the record to keep, reparents "
             "lookup children, and deletes duplicates. It is REFUSED if any losing record owns "
             "cascade-delete (master-detail) children."
    )
    return res_dict


@router.post("/api/resolution/validate-proposal")
async def resolution_validate_proposal(body: Optional[Dict] = Body(None)):
    if not oauth_token_storage.get_active_authorization():
        return JSONResponse(
            status_code=401,
            content={"valid": False, "preflightPassed": False, "code": "NOT_CONNECTED", "error": "Salesforce organization is not connected"},
        )
    raw_id = ((body or {}).get("proposalId") or (body or {}).get("transactionId") or "")
    prop_id = str(raw_id).strip()
    if not prop_id:
        return JSONResponse(
            status_code=400,
            content={
                "valid": False,
                "preflightPassed": False,
                "code": "PROPOSAL_ID_REQUIRED",
                "error": "Explicit proposalId is required to validate a merge proposal.",
            },
        )
    prop = proposal_engine.get_proposal(prop_id)
    if not prop:
        return JSONResponse(
            status_code=404,
            content={"valid": False, "preflightPassed": False, "error": f"Proposal {prop_id} not found"},
        )
    req_cluster = str((body or {}).get("clusterId") or "").strip()
    req_master = str((body or {}).get("masterRecordId") or "").strip()
    req_sobj = str((body or {}).get("sObjectType") or "").strip()
    req_secs = (body or {}).get("secondaryRecordIds")
    if req_cluster and req_cluster != str(prop.cluster_id or "").strip():
        return JSONResponse(status_code=400, content={"valid": False, "preflightPassed": False, "code": "PROPOSAL_MISMATCH", "error": "clusterId does not match proposal"})
    if req_sobj and salesforce_record_service.canonicalize_object(req_sobj) != salesforce_record_service.canonicalize_object(prop.s_object_type):
        return JSONResponse(status_code=400, content={"valid": False, "preflightPassed": False, "code": "PROPOSAL_MISMATCH", "error": "sObjectType does not match proposal"})
    if req_master and req_master != prop.master_record_id:
        return JSONResponse(status_code=400, content={"valid": False, "preflightPassed": False, "code": "PROPOSAL_MISMATCH", "error": "masterRecordId does not match proposal"})
    if isinstance(req_secs, list) and len(req_secs) > 0:
        clean_secs = {str(x).strip() for x in req_secs if x and str(x).strip()}
        if clean_secs != set(prop.secondary_record_ids):
            return JSONResponse(status_code=400, content={"valid": False, "preflightPassed": False, "code": "PROPOSAL_MISMATCH", "error": "secondaryRecordIds do not match proposal"})

    pre = proposal_engine.preflight_proposal(prop_id)
    passed = bool(pre.get("pass"))
    return {"valid": passed, "preflightPassed": passed, **pre}


def _overrides_match_approved(
    requested_overrides: Optional[Dict[str, Any]],
    approved_overrides: Optional[Dict[str, Any]],
) -> bool:
    """
    Returns True if execution-time overrides are omitted (None, meaning the approved
    proposal's overrides apply verbatim) or match the approved dict exactly
    (rejecting altered, added, or explicitly cleared overrides such as {}).
    """
    if requested_overrides is None:
        return True
    approved = approved_overrides or {}
    if set(requested_overrides.keys()) != set(approved.keys()):
        return False
    return all(
        type(approved[k]) is type(v) and approved[k] == v
        if isinstance(approved[k], bool) or isinstance(v, bool)
        else approved[k] == v
        for k, v in requested_overrides.items()
    )


@router.post("/api/resolution/execute-merge")
async def resolution_execute_merge(
    request: Request,
    source: Optional[str] = Query(None)
):
    body: Dict[str, Any] = {}
    try:
        parsed = await request.json()
        if isinstance(parsed, dict):
            body = parsed
    except Exception:
        pass

    s_obj = body.get("sObjectType") or "Account"
    canonical_obj = salesforce_record_service.canonicalize_object(s_obj)
    cluster_id = str(body.get("clusterId") or "").strip()
    raw_scan_id = body.get("scanId")
    scan_id = str(raw_scan_id).strip() if raw_scan_id not in (None, "") else None
    master_id = str(body.get("masterRecordId") or "").strip()
    raw_victims = body.get("secondaryRecordIds") or []
    victims = (
        list(dict.fromkeys(str(v).strip() for v in raw_victims if v and str(v).strip()))
        if isinstance(raw_victims, list)
        else []
    )
    raw_overrides = body.get("userOverrides")
    if raw_overrides is not None and not isinstance(raw_overrides, dict):
        return JSONResponse(
            status_code=400,
            content={"error": "userOverrides must be a JSON object when provided.", "code": "INVALID_MERGE_REQUEST"},
        )
    user_overrides: Dict[str, Any] = raw_overrides or {}
    raw_prop_id = body.get("proposalId")
    prop_id = str(raw_prop_id).strip() if raw_prop_id not in (None, "") else None
    user_confirmed = body.get("userConfirmed")
    typed_confirmation = body.get("confirmProduction")
    expected_original_values = body.get("expectedOriginalValues") if isinstance(body.get("expectedOriginalValues"), dict) else None
    snapshot_records = body.get("records") if isinstance(body.get("records"), list) else None
    # Execution may only reuse the values the operator actually previewed (never live re-derivation).
    preview_values = body.get("previewValues") if isinstance(body.get("previewValues"), dict) else None

    # 1. Require strict boolean true (reject omitted, null, false, strings, integers)
    if user_confirmed is not True:
        return JSONResponse(
            status_code=403,
            content={
                "error": "APPROVAL_REQUIRED: Explicit user confirmation (userConfirmed=true) is required before executing a merge.",
                "code": "APPROVAL_REQUIRED",
            },
        )

    # 2. Fail closed when disconnected or connected to a mock org fixture
    active = oauth_token_storage.get_active_authorization()
    if not active or not active.org_id:
        return JSONResponse(
            status_code=401,
            content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"},
        )
    if active.is_mock:
        return JSONResponse(
            status_code=403,
            content={"error": "Live merge execution is forbidden on mock org fixtures", "code": "MOCK_ORG_FORBIDDEN"},
        )
    if requires_typed_production_confirmation(active) and typed_confirmation != "CONFIRM":
        return _production_confirmation_error(active)
    active_org_id = active.org_id

    # 3. Require explicit clusterId and valid distinct record IDs on every live merge
    if not cluster_id:
        return JSONResponse(
            status_code=400,
            content={
                "error": "Explicit clusterId is required to execute a merge.",
                "code": "CLUSTER_ID_REQUIRED",
            },
        )

    if not master_id or not victims or master_id in victims:
        return JSONResponse(
            status_code=400,
            content={"error": "Valid masterRecordId and at least one distinct secondaryRecordId are required.", "code": "INVALID_MERGE_REQUEST"},
        )

    dev_mode = dev_testing_manager.is_enabled()
    prop: Optional[ExecutionProposal] = None

    # 4. Strictly bind execution to approved proposal (or verify cluster membership in Dev Testing Mode)
    if prop_id:
        raw_prop = proposal_engine.proposals.get(prop_id)
        if not raw_prop:
            return JSONResponse(
                status_code=404,
                content={"error": f"Proposal {prop_id} not found", "code": "PROPOSAL_NOT_FOUND"},
            )
        if not raw_prop.org_id or raw_prop.org_id != active_org_id:
            return JSONResponse(
                status_code=403,
                content={
                    "error": f"CROSS_ORG_PROPOSAL: Proposal {prop_id} belongs to org {raw_prop.org_id}, not active org {active_org_id}.",
                    "code": "CROSS_ORG_PROPOSAL",
                },
            )
        if raw_prop.status in (ProposalStatus.EXECUTED, ProposalStatus.EXECUTING):
            return JSONResponse(
                status_code=409,
                content={
                    "error": f"Proposal {prop_id} has status {raw_prop.status} and cannot be executed again.",
                    "code": "PROPOSAL_ALREADY_EXECUTED",
                },
            )
        if raw_prop.status in (ProposalStatus.REJECTED, ProposalStatus.CANCELLED):
            return JSONResponse(
                status_code=403,
                content={"error": f"APPROVAL_REQUIRED: Proposal {prop_id} was {raw_prop.status}.", "code": "APPROVAL_REQUIRED"},
            )
        if raw_prop.status != ProposalStatus.APPROVED and not dev_mode:
            return JSONResponse(
                status_code=403,
                content={"error": "APPROVAL_REQUIRED: Proposal must be approved before execution", "code": "APPROVAL_REQUIRED"},
            )

        # Verify request parameters match the approved ExecutionProposal verbatim
        prop_sobj = salesforce_record_service.canonicalize_object(raw_prop.s_object_type)
        prop_cluster_id = str(raw_prop.cluster_id or "").strip()
        prop_victims = list(dict.fromkeys(str(v).strip() for v in (raw_prop.secondary_record_ids or []) if v))
        if (
            canonical_obj != prop_sobj
            or cluster_id != prop_cluster_id
            or master_id != str(raw_prop.master_record_id or "").strip()
            or set(victims) != set(prop_victims)
            or (scan_id is not None and raw_prop.scan_id is not None and scan_id != raw_prop.scan_id)
        ):
            return JSONResponse(
                status_code=400,
                content={
                    "error": (
                        "PROPOSAL_MISMATCH: Execution request (sObjectType, clusterId, masterRecordId, "
                        "or secondaryRecordIds) does not match the approved proposal."
                    ),
                    "code": "PROPOSAL_MISMATCH",
                },
            )

        # Reject execution-time userOverrides that differ from approved proposal overrides
        if not _overrides_match_approved(raw_overrides, raw_prop.user_overrides):
            return JSONResponse(
                status_code=403,
                content={
                    "error": (
                        "OVERRIDE_MISMATCH: Execution-time userOverrides differ from the approved proposal. "
                        "Regenerate and re-approve the proposal with the desired overrides before merging."
                    ),
                    "code": "OVERRIDE_MISMATCH",
                },
            )

        prop = raw_prop
        # Re-verify authoritative values from the proposal
        canonical_obj = prop_sobj
        master_id = str(prop.master_record_id)
        victims = prop_victims
    else:
        if not dev_mode:
            return JSONResponse(
                status_code=403,
                content={"error": "APPROVAL_REQUIRED: Approved proposalId is required before executing a merge.", "code": "APPROVAL_REQUIRED"},
            )
        # Even in Developer Testing Mode, strictly enforce cluster existence & record membership
        matched_cluster, err_resp = await resolve_verified_cluster(canonical_obj, cluster_id, scan_id, active_org_id)
        if err_resp is not None:
            return err_resp
        mem_err = validate_cluster_membership(matched_cluster, cluster_id, master_id, victims)
        if mem_err is not None:
            return mem_err

    # Also enforce live cluster membership in Developer Testing Mode when executing an unapproved proposal
    if prop and prop.status != ProposalStatus.APPROVED and dev_mode:
        matched_cluster, err_resp = await resolve_verified_cluster(
            canonical_obj, cluster_id, prop.scan_id or scan_id, active_org_id
        )
        if err_resp is not None:
            return err_resp
        mem_err = validate_cluster_membership(matched_cluster, cluster_id, master_id, victims)
        if mem_err is not None:
            return mem_err

    # Filter surviving field updates strictly against describe metadata & approved proposal values
    describe_meta = None
    try:
        describe_meta = await salesforce_record_service.describe_object(canonical_obj)
    except Exception:
        describe_meta = None
    meta_map = build_field_meta_map(describe_meta)

    effective_patch: Dict[str, Any] = {}
    audit_changes_map: Dict[str, Dict[str, Any]] = {}
    if prop is not None:
        for fc in prop.field_changes or []:
            fn = fc.get("fieldName")
            if fn and is_survivorship_eligible_field(fn, lookup_field_meta(fn, meta_map)):
                effective_patch[fn] = fc.get("newValue")
                audit_changes_map[fn] = dict(fc)
        for k, v in (prop.user_overrides or {}).items():
            if is_survivorship_eligible_field(k, lookup_field_meta(k, meta_map)):
                effective_patch[k] = v
                old_val = audit_changes_map[k].get("oldValue") if k in audit_changes_map else None
                audit_changes_map[k] = {
                    "fieldName": k,
                    "sourceRecordId": "USER_OVERRIDE",
                    "oldValue": old_val,
                    "newValue": v,
                    "isOverride": True,
                }
        prop.status = ProposalStatus.EXECUTING
    else:
        # Dev Testing Mode without proposalId (cluster membership verified above)
        for k, v in user_overrides.items():
            if is_survivorship_eligible_field(k, lookup_field_meta(k, meta_map)):
                effective_patch[k] = v
                audit_changes_map[k] = {
                    "fieldName": k,
                    "sourceRecordId": "USER_OVERRIDE",
                    "oldValue": None,
                    "newValue": v,
                    "isOverride": True,
                }

    tx_id = f"TX-MERGE-{secrets.token_hex(6).upper()}"
    t0 = time.time()
    # B-3: track every record Salesforce confirmed as merged so a later round failure is audited
    # as PARTIAL with the exact surviving set, never as a blanket FAILED.
    merged_confirmed: List[str] = []

    try:
        # B-2/Q-3: the scan-time snapshot the operator approved must still match Salesforce, and the
        # master preview values used to compute the patch must be unchanged.
        master_preview = None
        if preview_values:
            master_preview = preview_values.get(master_id) or preview_values.get(str(master_id))
            if isinstance(master_preview, dict) and isinstance(master_preview.get("fields"), dict):
                master_preview = master_preview["fields"]
        res = await salesforce_soap_merge_client.execute_native_merge(
            s_object_type=canonical_obj,
            master_record_id=master_id,
            secondary_record_ids=victims,
            surviving_fields=effective_patch,
            expected_original_values=expected_original_values,
            master_preview_values=master_preview if isinstance(master_preview, dict) else None,
            records_for_snapshot=snapshot_records,
            progress_callback=_merged_progress_recorder(
                merged_confirmed, active_org_id, canonical_obj, master_id, victims
            ),
        )
        duration_ms = int(res.get("durationMs") or ((time.time() - t0) * 1000))
        audit_logged = False
        try:
            persistent_audit_store.record_transaction({
                "transactionId": tx_id,
                "orgId": active_org_id,
                "sObjectType": res.get("sObjectType") or canonical_obj,
                "masterRecordId": master_id,
                "duplicateRecordIds": list(res.get("mergedRecordIds") or victims),
                "status": res.get("status", "SUCCESS"),
                "source": res.get("source", "SALESFORCE_LIVE"),
                "isMock": bool(res.get("isMock", False)),
                "operationType": res.get("operationType") or "LIVE_MERGE",
                "durationMs": duration_ms,
                "fieldChanges": list(audit_changes_map.values()),
            })
            audit_logged = True
        except Exception:
            audit_logged = False

        enriched = {
            **res,
            "transactionId": tx_id,
            "clusterId": cluster_id,
            "auditLogged": audit_logged,
            # Q-2: every live result carries the org identity + environment it actually wrote to, so
            # the receipt can never imply a different (e.g. sandbox) target than the one used.
            "orgId": active_org_id,
            "orgEnvironment": getattr(active, "environment", None),
            "isProduction": is_production_org(active),
        }
        if prop:
            prop.status = ProposalStatus.EXECUTED
            prop.executed_at = res.get("executedAt")
            prop.execution_result = enriched
        return enriched
    except StaleRecordError as se:
        if prop:
            prop.status = ProposalStatus.FAILED
        _record_wizard_merge_failure(
            tx_id, active_org_id, canonical_obj, master_id, victims, str(se),
            int((time.time() - t0) * 1000), merged_ids=[], status="FAILED",
        )
        return JSONResponse(
            status_code=409,
            content={"error": str(se), "code": "STALE_RECORD", "staleRecordIds": se.stale_ids, "transactionId": tx_id},
        )
    except CascadeDeleteBlockedError as ce:
        if prop:
            prop.status = ProposalStatus.FAILED
        _record_wizard_merge_failure(
            tx_id, active_org_id, canonical_obj, master_id, victims, str(ce),
            int((time.time() - t0) * 1000), merged_ids=[], status="FAILED",
        )
        return JSONResponse(status_code=409, content={**ce.to_dict(), "transactionId": tx_id})
    except MergeExecutionError as mee:
        # Prefer the incrementally confirmed IDs; fall back to what the client reported.
        reported = list(mee.merged_so_far or [])
        merged = list(dict.fromkeys([*merged_confirmed, *reported])) or reported
        pending = list(mee.remaining_victims or [v for v in victims if v not in merged])
        status = "PARTIAL" if merged else "FAILED"
        if prop:
            prop.status = ProposalStatus.PARTIAL if merged else ProposalStatus.FAILED
        _record_wizard_merge_failure(
            tx_id, active_org_id, canonical_obj, master_id, victims, str(mee),
            int((time.time() - t0) * 1000), merged_ids=merged, status=status,
            operation_type="LIVE_MERGE", remaining_ids=pending,
        )
        return JSONResponse(
            status_code=409 if mee.code == "PARTIAL_MERGE" else (mee.status_code or 500),
            content={
                "error": str(mee),
                "status": status,
                "code": mee.code or ("PARTIAL_MERGE" if merged else "MERGE_FAILED"),
                "mergedRecordIds": merged,
                "remainingRecordIds": pending,
                "roundsCompleted": mee.rounds_completed,
                "masterValuesApplied": mee.master_values_applied,
                "transactionId": tx_id,
            },
        )
    except PermissionError as pe:
        if prop:
            prop.status = ProposalStatus.FAILED
        _record_wizard_merge_failure(tx_id, active_org_id, canonical_obj, master_id, victims, str(pe), int((time.time() - t0) * 1000))
        return JSONResponse(status_code=403, content={"error": str(pe), "transactionId": tx_id})
    except ValueError as ve:
        if prop:
            prop.status = ProposalStatus.FAILED
        _record_wizard_merge_failure(tx_id, active_org_id, canonical_obj, master_id, victims, str(ve), int((time.time() - t0) * 1000))
        return JSONResponse(status_code=400, content={"error": str(ve), "transactionId": tx_id})
    except Exception as e:
        if prop:
            prop.status = ProposalStatus.FAILED
        _record_wizard_merge_failure(tx_id, active_org_id, canonical_obj, master_id, victims, str(e), int((time.time() - t0) * 1000))
        return JSONResponse(status_code=500, content={"error": str(e), "transactionId": tx_id})


def _merged_progress_recorder(
    merged_confirmed: List[str],
    org_id: Optional[str],
    s_object_type: str,
    master_id: str,
    victims: List[str],
):
    """
    B-3: durable per-round bookkeeping for multi-round SOAP merges. The merge client calls this
    after EVERY round Salesforce confirmed, so a later round failure can be audited as PARTIAL
    with only the records that were really merged, plus the remaining set for safe resume.
    """

    def _record(progress: Dict[str, Any]) -> None:
        merged = [str(v) for v in (progress.get("mergedRecordIds") or []) if v]
        if not merged:
            return
        merged_confirmed[:] = merged
        remaining = [str(v) for v in (progress.get("remainingRecordIds") or []) if v]
        if not remaining:
            return
        try:
            persistent_audit_store.record_transaction({
                "transactionId": f"TX-MERGE-PROGRESS-{secrets.token_hex(6).upper()}",
                "orgId": org_id,
                "sObjectType": s_object_type,
                "masterRecordId": master_id,
                "duplicateRecordIds": merged,
                "status": "PARTIAL",
                "source": "SALESFORCE_LIVE",
                "isMock": False,
                "operationType": "LIVE_MERGE_PROGRESS",
                "errorMessage": (
                    f"Merge in progress: round {progress.get('roundsCompleted')} of "
                    f"{-(-len(victims) // SOAP_MAX_VICTIMS_PER_CALL) if victims else progress.get('roundsCompleted')} "
                    f"committed | unmergedRecordIds={','.join(remaining)}"
                ),
                "durationMs": 0,
                "fieldChanges": [],
            })
        except Exception:
            pass

    return _record


def _record_wizard_merge_failure(
    tx_id: str,
    org_id: str,
    s_object_type: str,
    master_id: str,
    victims: List[str],
    error_message: str,
    duration_ms: int,
    merged_ids: Optional[List[str]] = None,
    status: str = "FAILED",
    operation_type: str = "LIVE_MERGE",
    remaining_ids: Optional[List[str]] = None,
) -> None:
    """
    Records the real outcome. Finding B-3: when some records were already merged, the audit row is
    PARTIAL and only the actually merged IDs are stored; the unmerged IDs are kept in the error text.
    """
    merged = list(merged_ids or [])
    # Prefer the merge client's own remaining set; fall back to the requested victims minus merged.
    unmerged = list(dict.fromkeys(
        [v for v in (remaining_ids or []) if v and v not in merged]
        or [v for v in victims if v not in merged]
    ))
    # B-3: a partially merged cluster is PARTIAL even if the caller passed the default.
    resolved_status = "PARTIAL" if merged else status
    note = f"{error_message} | unmergedRecordIds={','.join(unmerged)}" if unmerged else error_message
    try:
        persistent_audit_store.record_transaction({
            "transactionId": tx_id,
            "orgId": org_id,
            "sObjectType": s_object_type,
            "masterRecordId": master_id,
            "duplicateRecordIds": merged if merged else list(victims),
            "status": resolved_status,
            "source": "SALESFORCE_LIVE",
            "isMock": False,
            "operationType": operation_type,
            "errorMessage": note,
            "durationMs": duration_ms,
            "fieldChanges": [],
        })
    except Exception:
        pass


def _server_issue_lookup(records: List[Dict[str, Any]], s_object_type: str, default_region: str) -> List[Dict[str, Any]]:
    """Recomputes the authoritative Data Quality rule engine output for the requested records."""
    return DataQualityEngine.audit_quality_issues(records, s_object_type, default_region)


def _normalize_compare(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip().lower()


def _find_server_issue(
    issues: List[Dict[str, Any]],
    record_id: str,
    field_name: str,
) -> Optional[Dict[str, Any]]:
    for issue in issues:
        if (
            str(issue.get("recordId") or "") == record_id
            and str(issue.get("fieldName") or "") == field_name
        ):
            return issue
    return None


@router.post("/api/resolution/apply-cleanup")
async def resolution_apply_cleanup(
    request: Request,
    s_object_type: Optional[str] = Query("Account", alias="sObjectType"),
    default_region: str = Query("US", alias="defaultRegion"),
):
    """
    Executes approved field cleanup updates against live Salesforce records.

    Wave 1 hardening (Findings Q-3 / B-2):
      * ``currentValue`` is MANDATORY on every item; arbitrary field/value payloads are rejected.
      * The proposed value must equal the server-recomputed Data Quality rule output for the live
        record (the extension can no longer invent a value to write).
      * Records are re-read from Salesforce; any change since the scan (or a changed
        SystemModstamp/LastModifiedDate) is rejected with HTTP 409 STALE_RECORD and nothing is written.
      * Result payload always surfaces failed counts, Salesforce error text and stale rejections.
    """
    try:
        raw_body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"error": "Invalid JSON body", "recordsModifiedCount": 0})

    if isinstance(raw_body, list):
        s_obj = s_object_type or "Account"
        items = raw_body
        prop_id = None
        is_array_payload = True
    elif isinstance(raw_body, dict):
        s_obj = raw_body.get("sObjectType") or s_object_type or "Account"
        items = raw_body.get("items") or []
        prop_id = raw_body.get("proposalId") or raw_body.get("transactionId")
        default_region = str(raw_body.get("defaultRegion") or default_region or "US")
        is_array_payload = False
    else:
        return JSONResponse(status_code=400, content={"error": "Expected JSON array or object", "recordsModifiedCount": 0})

    canonical = salesforce_record_service.canonicalize_object(s_obj)

    # 1. Validate connected live Salesforce org & OAuth authorization
    active = oauth_token_storage.get_active_authorization()
    if not active:
        return JSONResponse(
            status_code=401,
            content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED", "recordsModifiedCount": 0}
        )
    if active.is_mock:
        return JSONResponse(
            status_code=403,
            content={
                "error": "Live cleanup execution is forbidden on mock org fixtures",
                "code": "MOCK_ORG_FORBIDDEN",
                "recordsModifiedCount": 0
            }
        )

    token = await salesforce_oauth_service.ensure_valid_access_token()
    if not token:
        return JSONResponse(
            status_code=401,
            content={"error": "Salesforce access token expired or unavailable", "code": "AUTH_EXPIRED", "recordsModifiedCount": 0}
        )

    # 2. Enforce approval / explicit user confirmation gate
    prop = proposal_engine.get_proposal(prop_id) if prop_id else None
    if prop_id:
        if not prop:
            return JSONResponse(status_code=404, content={"error": f"Proposal {prop_id} not found", "recordsModifiedCount": 0})
        if prop.status != ProposalStatus.APPROVED and not dev_testing_manager.is_enabled():
            return JSONResponse(
                status_code=403,
                content={"error": "APPROVAL_REQUIRED: Proposal must be approved before cleanup execution", "code": "APPROVAL_REQUIRED", "recordsModifiedCount": 0}
            )
    elif not is_array_payload and not dev_testing_manager.is_enabled():
        if not all(isinstance(it, dict) and it.get("approved") is True for it in items):
            return JSONResponse(
                status_code=403,
                content={"error": "APPROVAL_REQUIRED: Cleanups require proposal or item approval", "code": "APPROVAL_REQUIRED", "recordsModifiedCount": 0}
            )

    # Filter to explicitly approved items
    approved_items: List[Dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        if is_array_payload and it.get("approved") is not True:
            continue
        if not is_array_payload and it.get("approved") is False:
            continue
        approved_items.append(it)

    if not approved_items:
        return JSONResponse(
            status_code=400,
            content={"error": "No cleanups were approved by user", "recordsModifiedCount": 0}
        )

    # 3. Validate record state & group field updates per recordId
    describe_meta_cleanup = None
    try:
        describe_meta_cleanup = await salesforce_record_service.describe_object(canonical)
    except Exception:
        describe_meta_cleanup = None
    cleanup_meta_map = build_field_meta_map(describe_meta_cleanup)

    grouped_updates: Dict[str, Dict[str, Dict[str, Any]]] = {}
    live_records_by_id: Dict[str, Optional[Dict[str, Any]]] = {}
    stale_rejected: List[Dict[str, Any]] = []
    failed_items: List[Dict[str, Any]] = []
    recomputed_issues_by_record: Dict[str, List[Dict[str, Any]]] = {}

    for it in approved_items:
        rid = str(it.get("recordId") or "").strip()
        field_name = str(it.get("fieldName") or "").strip()
        proposed_val = it.get("proposedValue") if "proposedValue" in it else it.get("suggestedValue")
        # Q-3: currentValue is mandatory - never trust an omitted baseline.
        expected_cur = it.get("currentValue") if "currentValue" in it else None

        if not rid or not field_name:
            failed_items.append({"recordId": rid, "fieldName": field_name, "error": "Missing recordId/fieldName"})
            continue
        if expected_cur is None:
            failed_items.append({
                "recordId": rid,
                "fieldName": field_name,
                "error": "MISSING_CURRENT_VALUE: currentValue is required for live cleanup",
                "code": "MISSING_CURRENT_VALUE",
            })
            continue
        if proposed_val is None or str(proposed_val) == "POPULATE_REQUIRED":
            failed_items.append({
                "recordId": rid,
                "fieldName": field_name,
                "error": "Invalid or non-actionable field cleanup payload",
            })
            continue

        fmeta = lookup_field_meta(field_name, cleanup_meta_map)
        if FieldSurvivorshipEngine.is_system_read_only(field_name, fmeta):
            failed_items.append({"recordId": rid, "fieldName": field_name, "error": f"Field '{field_name}' is system/read-only"})
            continue

        if rid not in live_records_by_id:
            live_records_by_id[rid] = await salesforce_record_service.get_record(canonical, rid, force_refresh=True)

        live_rec = live_records_by_id[rid]
        if not live_rec:
            failed_items.append({"recordId": rid, "fieldName": field_name, "error": f"Record {rid} not found on live org {active.org_id}"})
            continue

        actual_current = live_rec.get(field_name)
        if not SalesforceSoapMergeClient.records_match(expected_cur, actual_current):
            stale_rejected.append({
                "recordId": rid,
                "fieldName": field_name,
                "reason": "CURRENT_VALUE_CHANGED",
                "expectedValue": expected_cur,
                "actualValue": actual_current,
            })
            continue

        # Server-side value recomputation: the rule engine output for the LIVE record is authoritative.
        if rid not in recomputed_issues_by_record:
            recomputed_issues_by_record[rid] = _server_issue_lookup([live_rec], canonical, default_region)
        server_issue = _find_server_issue(recomputed_issues_by_record[rid], rid, field_name)
        server_suggested = None if server_issue is None else server_issue.get("suggestedValue")
        if (
            server_issue is None
            or server_issue.get("cleanupEligible") is not True
            or server_suggested is None
            or not SalesforceSoapMergeClient.records_match(server_suggested, proposed_val)
        ):
            failed_items.append({
                "recordId": rid,
                "fieldName": field_name,
                "error": (
                    "VALUE_NOT_SERVER_VERIFIED: the requested value is not the current rule-engine "
                    f"output for this record (server suggests {server_suggested!r})"
                ),
                "code": "VALUE_NOT_SERVER_VERIFIED",
                "serverSuggestedValue": server_suggested,
            })
            continue

        grouped_updates.setdefault(rid, {})[field_name] = {
            "oldValue": actual_current,
            "newValue": server_suggested,
        }

    if stale_rejected and not grouped_updates:
        # Nothing was written: surface a hard 409 so the operator re-scans.
        return JSONResponse(
            status_code=409,
            content={
                "error": "STALE_RECORD: one or more records changed since the scan; no cleanups were applied.",
                "code": "STALE_RECORD",
                "status": "STALE_REJECTED",
                "orgId": active.org_id,
                "sObjectType": canonical,
                "recordsModifiedCount": 0,
                "fieldUpdatesCount": 0,
                "staleRejectedCount": len(stale_rejected),
                "staleRejectedItems": stale_rejected,
                "failedCount": len(failed_items),
                "failedItems": failed_items,
            },
        )

    # 4. Execute live Salesforce REST PATCH per validated record
    t0 = time.time()
    modified_record_ids: List[str] = []
    modified_fields: List[str] = []
    applied_updates_count = 0
    all_field_changes: List[Dict[str, Any]] = []

    # Wave 2 / F-4: cleanup updates are batched through sObject Collections (<=200 per call) with
    # Describe metadata resolved once for the batch, instead of one REST PATCH per record.
    bulk_payload = [
        {"Id": rid, "fields": {fn: info["newValue"] for fn, info in field_map.items()}}
        for rid, field_map in grouped_updates.items()
    ]
    bulk_response: Dict[str, Any] = {}
    bulk_failures: Dict[str, str] = {}
    try:
        if bulk_payload:
            bulk_response = await salesforce_record_service.update_records_bulk(
                canonical, bulk_payload, max_per_call=200
            )
        for entry in bulk_response.get("results", []):
            if not entry.get("success"):
                bulk_failures[entry.get("Id")] = str(entry.get("errors") or "Salesforce rejected the update")
    except Exception as exc:
        # Whole-batch failure (guard pause, auth, transport): report every record as failed, never
        # pretend anything was written.
        for item in bulk_payload:
            bulk_failures[item["Id"]] = str(exc)

    for rid, field_map in grouped_updates.items():
        patch_payload = {fn: info["newValue"] for fn, info in field_map.items()}
        try:
            if rid in bulk_failures:
                raise RuntimeError(bulk_failures[rid])
            modified_record_ids.append(rid)
            for fn, info in field_map.items():
                if fn not in modified_fields:
                    modified_fields.append(fn)
                applied_updates_count += 1
                all_field_changes.append({
                    "fieldName": fn,
                    "sourceRecordId": rid,
                    "oldValue": info["oldValue"],
                    "newValue": info["newValue"],
                    "isOverride": False
                })
        except Exception as exc:
            failed_items.append({
                "recordId": rid,
                "fields": list(patch_payload.keys()),
                "error": str(exc),
                "salesforceError": str(exc),
            })

    duration_ms = int((time.time() - t0) * 1000)
    operation_id = f"OP-CLEANUP-{hashlib.sha256(f'{active.org_id}_{canonical}_{time.time()}'.encode()).hexdigest()[:12]}"
    stale_rejected_count = len(stale_rejected)

    if modified_record_ids and (failed_items or stale_rejected):
        overall_status = "PARTIALLY_COMPLETED"
    elif modified_record_ids:
        overall_status = "SUCCESS"
    elif stale_rejected_count > 0 and not failed_items:
        overall_status = "STALE_REJECTED"
    else:
        overall_status = "FAILED"

    audit_logged = False
    if modified_record_ids or failed_items or stale_rejected:
        try:
            persistent_audit_store.record_transaction({
                "transactionId": operation_id,
                "orgId": active.org_id,
                "sObjectType": canonical,
                "masterRecordId": modified_record_ids[0] if modified_record_ids else (failed_items[0].get("recordId") or "NONE"),
                "duplicateRecordIds": modified_record_ids[1:] if len(modified_record_ids) > 1 else [],
                "status": overall_status,
                "source": "SALESFORCE_LIVE",
                "isMock": False,
                "operationType": "BULK_CLEANUP",
                "errorMessage": "; ".join(f.get("error", "") for f in failed_items[:5]) if failed_items else None,
                "durationMs": duration_ms,
                "fieldChanges": all_field_changes
            })
            audit_logged = True
        except Exception:
            audit_logged = False

    if prop and modified_record_ids and not failed_items:
        prop.status = ProposalStatus.EXECUTED
        prop.executed_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    http_code = 200 if (modified_record_ids or stale_rejected_count > 0) else 422
    failed_error_messages = list(dict.fromkeys(
        str(f.get("salesforceError") or f.get("error") or "") for f in failed_items if f.get("error") or f.get("salesforceError")
    ))[:10]
    return JSONResponse(
        status_code=http_code,
        content={
            "status": overall_status,
            "operationId": operation_id,
            "orgId": active.org_id,
            "orgEnvironment": active.environment,
            "isProduction": is_production_org(active),
            "sObjectType": canonical,
            "recordsModifiedCount": len(modified_record_ids),
            "modifiedRecordIds": modified_record_ids,
            "fieldUpdatesCount": applied_updates_count,
            "staleRejectedCount": stale_rejected_count,
            "staleRejectedItems": stale_rejected,
            "failedCount": len(failed_items),
            "failedItems": failed_items,
            "salesforceErrors": failed_error_messages,
            "fieldsModified": modified_fields,
            "auditLogged": audit_logged,
            "durationMs": duration_ms,
            "message": (
                f"Applied {applied_updates_count} live field update(s) across {len(modified_record_ids)} record(s). "
                f"{stale_rejected_count} record(s) rejected as stale, {len(failed_items)} item(s) failed."
            )
        }
    )
