from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from app.api.duplicates import _ensure_object_scanned
from app.execution.bulk_merge_orchestrator import bulk_merge_orchestrator
from app.salesforce.token_storage import oauth_token_storage

router = APIRouter(prefix="/api/bulk-merge", tags=["Bulk Merge Orchestrator"])


class CreateBulkJobPayload(BaseModel):
    sObjectType: Optional[str] = "Account"
    policyName: Optional[str] = "CONSERVATIVE_HIGH_CONFIDENCE"
    clusterIds: Optional[List[str]] = None


class ApproveBulkJobPayload(BaseModel):
    userConfirmed: Any = False
    approvedBy: Optional[str] = "ExtensionUser"
    notes: Optional[str] = None
    executeImmediately: Any = False


@router.get("/policies")
async def get_bulk_policies():
    return bulk_merge_orchestrator.get_policies()


@router.post("/jobs")
async def create_bulk_merge_job(payload: Optional[CreateBulkJobPayload] = Body(None)):
    active = oauth_token_storage.get_active_authorization()
    if not active:
        return JSONResponse(status_code=401, content={"error": "Salesforce organization is not connected"})
    if active.is_mock:
        return JSONResponse(
            status_code=403,
            content={"error": "Bulk merge execution cannot be scheduled against mock org fixtures", "code": "MOCK_ORG_FORBIDDEN"}
        )

    org_id = active.org_id
    s_obj = payload.sObjectType if payload and payload.sObjectType else "Account"
    policy_name = payload.policyName if payload and payload.policyName else "CONSERVATIVE_HIGH_CONFIDENCE"

    scanned = await _ensure_object_scanned(s_obj)
    clusters = scanned.get("clusters", [])

    if payload and payload.clusterIds:
        clusters = [c for c in clusters if c.get("clusterId") in payload.clusterIds]

    if not clusters:
        return JSONResponse(
            status_code=400,
            content={"error": f"No duplicate clusters available for bulk merge on {s_obj}"}
        )

    from app.salesforce.record_service import salesforce_record_service
    describe_meta = None
    try:
        describe_meta = await salesforce_record_service.describe_object(s_obj)
    except Exception:
        describe_meta = None
    job = bulk_merge_orchestrator.create_job(org_id, s_obj, clusters, policy_name, describe_meta=describe_meta)

    return {
        "jobId": job.job_id,
        "status": job.status.value,
        "approvalRequired": True,
        "totalClusters": job.total_clusters,
        "started": False,
        "message": (
            f"Bulk merge job {job.job_id} queued in PENDING_APPROVAL for {job.total_clusters} cluster(s). "
            f"Call POST /api/bulk-merge/jobs/{job.job_id}/approve to authorize execution."
        ),
    }


def _get_owned_bulk_job(job_id: str):
    """Returns job ONLY if an active org is connected AND owns the job (fails closed when disconnected)."""
    active = oauth_token_storage.get_active_authorization()
    if not active or not active.org_id:
        return None
    job = bulk_merge_orchestrator.jobs.get(job_id)
    if not job:
        return None
    if not job.org_id or job.org_id != active.org_id:
        return None
    return job


@router.post("/jobs/{job_id}/approve")
async def approve_bulk_merge_job(job_id: str, payload: Optional[ApproveBulkJobPayload] = Body(None)):
    active = oauth_token_storage.get_active_authorization()
    if not active or not active.org_id:
        return JSONResponse(status_code=401, content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"})
    if active.is_mock:
        return JSONResponse(status_code=403, content={"error": "Bulk merge approval is forbidden on mock org fixtures", "code": "MOCK_ORG_FORBIDDEN"})
    if not _get_owned_bulk_job(job_id):
        return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found"})

    confirmed = payload.userConfirmed if payload is not None else False
    if confirmed is not True:
        return JSONResponse(
            status_code=403,
            content={
                "error": "APPROVAL_REQUIRED: Explicit user confirmation (userConfirmed=true) is required to approve a bulk merge job.",
                "code": "APPROVAL_REQUIRED",
            },
        )
    approved_by = (payload.approvedBy or "ExtensionUser") if payload is not None else "ExtensionUser"
    notes = payload.notes if payload is not None else None
    exec_now = (payload.executeImmediately is True) if payload is not None else False

    try:
        job = bulk_merge_orchestrator.approve_job(job_id, True, approved_by, notes)
    except KeyError:
        return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found"})
    except PermissionError as pe:
        return JSONResponse(status_code=403, content={"error": str(pe), "code": "APPROVAL_REQUIRED"})
    except ValueError as ve:
        return JSONResponse(status_code=400, content={"error": str(ve)})

    started = False
    if exec_now:
        started = bulk_merge_orchestrator.start_job(job_id)

    return {
        "jobId": job.job_id,
        "status": job.status.value,
        "approvedBy": job.approved_by,
        "approvedAt": job.approved_at,
        "started": started,
        "message": f"Bulk merge job {job_id} approved" + (" and started" if started else ""),
    }


@router.get("/jobs")
async def list_bulk_jobs():
    active = oauth_token_storage.get_active_authorization()
    if not active or not active.org_id:
        return JSONResponse(status_code=401, content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"})
    jobs = [j for j in bulk_merge_orchestrator.jobs.values() if j.org_id == active.org_id]
    return [job.to_dict() for job in jobs]


@router.get("/jobs/{job_id}")
async def get_bulk_job_status(job_id: str):
    if not oauth_token_storage.get_active_authorization():
        return JSONResponse(status_code=401, content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"})
    job = _get_owned_bulk_job(job_id)
    if job:
        return job.to_dict()
    return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found"})


@router.post("/jobs/{job_id}/pause")
async def pause_bulk_job(job_id: str):
    if not oauth_token_storage.get_active_authorization():
        return JSONResponse(status_code=401, content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"})
    if not _get_owned_bulk_job(job_id):
        return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found"})
    success = bulk_merge_orchestrator.pause_job(job_id)
    if success:
        return {"status": "PAUSE_REQUESTED", "jobId": job_id}
    return JSONResponse(status_code=400, content={"error": f"Job {job_id} cannot be paused"})


@router.post("/jobs/{job_id}/resume")
async def resume_bulk_job(job_id: str):
    active = oauth_token_storage.get_active_authorization()
    if not active:
        return JSONResponse(status_code=401, content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"})
    if active.is_mock:
        return JSONResponse(status_code=403, content={"error": "Bulk merge execution is forbidden on mock org fixtures", "code": "MOCK_ORG_FORBIDDEN"})
    if not _get_owned_bulk_job(job_id):
        return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found"})
    try:
        success = bulk_merge_orchestrator.start_job(job_id)
    except PermissionError as pe:
        return JSONResponse(status_code=403, content={"error": str(pe), "code": "APPROVAL_REQUIRED"})
    if success:
        return {"status": "RESUMED", "jobId": job_id}
    return JSONResponse(status_code=400, content={"error": f"Job {job_id} cannot be resumed"})


@router.post("/jobs/{job_id}/cancel")
async def cancel_bulk_job(job_id: str):
    if not oauth_token_storage.get_active_authorization():
        return JSONResponse(status_code=401, content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"})
    if not _get_owned_bulk_job(job_id):
        return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found"})
    success = bulk_merge_orchestrator.cancel_job(job_id)
    if success:
        return {"status": "CANCELLED", "jobId": job_id}
    return JSONResponse(status_code=400, content={"error": f"Job {job_id} cannot be cancelled"})
