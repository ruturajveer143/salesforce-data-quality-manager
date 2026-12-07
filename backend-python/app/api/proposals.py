import hashlib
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
from app.salesforce.oauth import salesforce_oauth_service
from app.salesforce.record_service import evaluate_object_capabilities, salesforce_record_service
from app.salesforce.soap_merge import salesforce_soap_merge_client
from app.salesforce.token_storage import oauth_token_storage

router = APIRouter(tags=["Proposals & Execution"])


class ApproveRejectPayload(BaseModel):
    userNotes: Optional[str] = None
    reason: Optional[str] = None


class ExecutePayload(BaseModel):
    userConfirmed: Optional[bool] = True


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
    try:
        notes = payload.userNotes if payload else None
        prop = proposal_engine.approve_proposal(proposal_id, notes)
        return {"status": "APPROVED", "proposalId": proposal_id, "proposal": prop.to_dict()}
    except KeyError:
        return JSONResponse(status_code=404, content={"error": f"Proposal {proposal_id} not found"})


@router.post("/api/proposals/{proposal_id}/reject")
@router.post("/api/proposals/{proposal_id}/cancel")
async def reject_proposal_endpoint(proposal_id: str, payload: Optional[ApproveRejectPayload] = Body(None)):
    try:
        reason = (payload.reason or payload.userNotes) if payload else None
        prop = proposal_engine.reject_proposal(proposal_id, reason)
        return {"status": "REJECTED", "proposalId": proposal_id, "proposal": prop.to_dict()}
    except KeyError:
        return JSONResponse(status_code=404, content={"error": f"Proposal {proposal_id} not found"})


@router.post("/api/proposals/{proposal_id}/preflight")
async def preflight_proposal_endpoint(proposal_id: str):
    try:
        return proposal_engine.preflight_proposal(proposal_id)
    except KeyError:
        return JSONResponse(status_code=404, content={"error": f"Proposal {proposal_id} not found"})


@router.post("/api/proposals/{proposal_id}/execute")
async def execute_proposal_endpoint(proposal_id: str, payload: Optional[ExecutePayload] = Body(None)):
    try:
        confirmed = payload.userConfirmed if payload else True
        res = await proposal_engine.execute_proposal(proposal_id, confirmed)
        return {
            "status": "EXECUTED",
            "proposalId": proposal_id,
            "durationMs": res.get("durationMs", 150),
            "result": res
        }
    except KeyError:
        return JSONResponse(status_code=404, content={"error": f"Proposal {proposal_id} not found"})
    except PermissionError as pe:
        return JSONResponse(status_code=403, content={"error": str(pe), "code": "APPROVAL_REQUIRED"})
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


# Resolution endpoints for Merge Safety Preview Wizard
@router.post("/api/resolution/merge-proposal")
async def resolution_merge_proposal(
    request: Request,
    s_object_type: Optional[str] = Query("Account", alias="sObjectType")
):
    body = {}
    try:
        body = await request.json()
    except Exception:
        pass

    s_obj = body.get("sObjectType") or s_object_type or "Account"
    cluster_id = body.get("clusterId")
    master_id = body.get("masterRecordId")
    user_overrides = body.get("userOverrides") or {}

    scanned = await _ensure_object_scanned(s_obj)
    clusters = scanned.get("clusters", [])

    matched_cluster = None
    if cluster_id:
        matched_cluster = next((c for c in clusters if c.get("clusterId") == cluster_id), None)
    if not matched_cluster and clusters:
        matched_cluster = clusters[0]

    if not matched_cluster:
        return JSONResponse(status_code=404, content={"error": "No duplicate clusters found for object"})

    records = matched_cluster.get("records", [])
    effective_master = master_id or matched_cluster.get("suggestedMasterId") or records[0].get("Id")
    victims = [r.get("Id") for r in records if r.get("Id") != effective_master]

    describe_meta = None
    try:
        describe_meta = await salesforce_record_service.describe_object(s_obj)
    except Exception:
        describe_meta = None
    meta_map = build_field_meta_map(describe_meta)

    plan = FieldSurvivorshipEngine.build_survivorship_plan(
        records, effective_master, user_overrides, describe_meta=describe_meta
    )

    # Build fieldDiffs list with accurate describe-based read-only/system markers for UI wizard
    master_rec = next((r for r in records if r.get("Id") == effective_master), records[0])
    all_keys = sorted({k for r in records for k in r.keys()} - {"attributes", "isMerged", "mergedIntoId", "mergedAt"})
    field_diffs = []
    for fk in all_keys:
        fmeta = lookup_field_meta(fk, meta_map)
        is_ro = FieldSurvivorshipEngine.is_system_read_only(fk, fmeta)
        m_val = master_rec.get(fk)
        candidates = {r.get("Id"): r.get(fk) for r in records if r.get("Id")}
        distinct_vals = {str(v).strip() for v in candidates.values() if v is not None and str(v).strip() != ""}
        field_diffs.append({
            "fieldName": fk,
            "isReadOnly": is_ro,
            "hasConflict": len(distinct_vals) > 1,
            "masterValue": m_val,
            "survivingValue": plan["survivingFields"].get(fk, m_val),
            "candidateValues": candidates,
            "strategyApplied": "SYSTEM_PROTECTED" if is_ro else "USE_NON_EMPTY_VALUE",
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
    active_auth = oauth_token_storage.get_active_authorization()
    field_labels = {
        f.get("name"): f.get("label", f.get("name"))
        for f in (describe_meta.get("fields", []) if isinstance(describe_meta, dict) else [])
        if f.get("name")
    }

    prop_id = f"PROP-MERGE-{matched_cluster.get('clusterId')}"
    prop = ExecutionProposal(
        proposal_id=prop_id,
        s_object_type=s_obj,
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
    res_dict["safetyNotice"] = (
        "Native Salesforce CRM merge transfers supported Opportunities, Cases, Contacts, and Tasks to the kept record and moves merged records to the Recycle Bin."
        if is_native_strategy
        else "Custom object consolidation updates selected fields on the record to keep, moves supported child relationships, and removes duplicates cleanly."
    )
    return res_dict


@router.post("/api/resolution/validate-proposal")
async def resolution_validate_proposal(body: Optional[Dict] = Body(None)):
    prop_id = body.get("proposalId") if body else None
    if not prop_id:
        return {"valid": True, "preflightPassed": True}
    return proposal_engine.preflight_proposal(prop_id)


@router.post("/api/resolution/execute-merge")
async def resolution_execute_merge(
    request: Request,
    source: Optional[str] = Query(None)
):
    body = {}
    try:
        body = await request.json()
    except Exception:
        pass

    s_obj = body.get("sObjectType") or "Account"
    master_id = body.get("masterRecordId")
    victims = body.get("secondaryRecordIds") or []
    user_overrides = body.get("userOverrides") or {}
    prop_id = body.get("proposalId")

    # If proposal exists, check approval status unless Developer Testing Mode is ON
    prop = proposal_engine.get_proposal(prop_id) if prop_id else None
    if prop and prop.status != ProposalStatus.APPROVED and not dev_testing_manager.is_enabled():
        return JSONResponse(
            status_code=403,
            content={"error": "APPROVAL_REQUIRED: Proposal must be approved before execution", "code": "APPROVAL_REQUIRED"}
        )

    if not prop and not dev_testing_manager.is_enabled():
        return JSONResponse(
            status_code=403,
            content={"error": "APPROVAL_REQUIRED: Explicit user approval required", "code": "APPROVAL_REQUIRED"}
        )

    # Filter userOverrides strictly against describe metadata before execution
    describe_meta = None
    try:
        describe_meta = await salesforce_record_service.describe_object(s_obj)
    except Exception:
        describe_meta = None
    meta_map = build_field_meta_map(describe_meta)
    filtered_overrides = {
        k: v for k, v in (user_overrides or {}).items()
        if is_survivorship_eligible_field(k, lookup_field_meta(k, meta_map))
    }

    try:
        res = await salesforce_soap_merge_client.execute_native_merge(
            s_object_type=s_obj,
            master_record_id=master_id,
            secondary_record_ids=victims,
            surviving_fields=filtered_overrides
        )
        if prop:
            prop.status = ProposalStatus.EXECUTED
            prop.executed_at = res.get("executedAt")
            prop.execution_result = res
        return res
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@router.post("/api/resolution/apply-cleanup")
async def resolution_apply_cleanup(
    request: Request,
    s_object_type: Optional[str] = Query("Account", alias="sObjectType")
):
    """
    Executes approved field cleanup updates against live Salesforce records.
    Supports both the Chrome Extension array payload ([{recordId, fieldName, ...}])
    and structured object payloads ({sObjectType, items, proposalId}).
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
        # Structured payload without proposalId must have Developer Testing Mode or explicit item approval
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
    stale_rejected_count = 0
    failed_items: List[Dict[str, Any]] = []

    for it in approved_items:
        rid = str(it.get("recordId") or "").strip()
        field_name = str(it.get("fieldName") or "").strip()
        proposed_val = it.get("proposedValue") if "proposedValue" in it else it.get("suggestedValue")
        expected_cur = it.get("currentValue") if "currentValue" in it else it.get("originalValue")

        if not rid or not field_name or proposed_val is None or str(proposed_val) == "POPULATE_REQUIRED":
            failed_items.append({"recordId": rid, "fieldName": field_name, "error": "Invalid or non-actionable field cleanup payload"})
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
        if expected_cur is not None and str(expected_cur).strip() != str(actual_current or "").strip():
            stale_rejected_count += 1
            continue

        grouped_updates.setdefault(rid, {})[field_name] = {
            "oldValue": actual_current,
            "newValue": proposed_val
        }

    # 4. Execute live Salesforce REST PATCH per validated record
    t0 = time.time()
    modified_record_ids: List[str] = []
    modified_fields: List[str] = []
    applied_updates_count = 0
    all_field_changes: List[Dict[str, Any]] = []

    for rid, field_map in grouped_updates.items():
        patch_payload = {fn: info["newValue"] for fn, info in field_map.items()}
        try:
            await salesforce_record_service.update_record(canonical, rid, patch_payload)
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
            failed_items.append({"recordId": rid, "fields": list(patch_payload.keys()), "error": str(exc)})

    duration_ms = int((time.time() - t0) * 1000)
    operation_id = f"OP-CLEANUP-{hashlib.sha256(f'{active.org_id}_{canonical}_{time.time()}'.encode()).hexdigest()[:12]}"

    if modified_record_ids and failed_items:
        overall_status = "PARTIALLY_COMPLETED"
    elif modified_record_ids:
        overall_status = "SUCCESS"
    elif stale_rejected_count > 0 and not failed_items:
        overall_status = "STALE_REJECTED"
    else:
        overall_status = "FAILED"

    audit_logged = False
    if modified_record_ids or failed_items:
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
    return JSONResponse(
        status_code=http_code,
        content={
            "status": overall_status,
            "operationId": operation_id,
            "orgId": active.org_id,
            "sObjectType": canonical,
            "recordsModifiedCount": len(modified_record_ids),
            "modifiedRecordIds": modified_record_ids,
            "fieldUpdatesCount": applied_updates_count,
            "staleRejectedCount": stale_rejected_count,
            "failedCount": len(failed_items),
            "failedItems": failed_items,
            "fieldsModified": modified_fields,
            "auditLogged": audit_logged,
            "durationMs": duration_ms,
            "message": f"Applied {applied_updates_count} live field update(s) across {len(modified_record_ids)} record(s)"
        }
    )
