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
    userConfirmed: bool = True
    approvedBy: Optional[str] = "ExtensionUser"
    notes: Optional[str] = None
    executeImmediately: bool = True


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

    job = bulk_merge_orchestrator.create_job(org_id, s_obj, clusters, policy_name)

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


@router.post("/jobs/{job_id}/approve")
async def approve_bulk_merge_job(job_id: str, payload: Optional[ApproveBulkJobPayload] = Body(None)):
    confirmed = payload.userConfirmed if payload else True
    approved_by = payload.approvedBy if payload else "ExtensionUser"
    notes = payload.notes if payload else None
    exec_now = payload.executeImmediately if payload else True

    try:
        job = bulk_merge_orchestrator.approve_job(job_id, confirmed, approved_by, notes)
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
    org_id = active.org_id if active else None
    jobs = list(bulk_merge_orchestrator.jobs.values())
    if org_id:
        jobs = [j for j in jobs if j.org_id == org_id]
    return [job.to_dict() for job in jobs]


@router.get("/jobs/{job_id}")
async def get_bulk_job_status(job_id: str):
    job = bulk_merge_orchestrator.jobs.get(job_id)
    if job:
        return job.to_dict()
    return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found"})


@router.post("/jobs/{job_id}/pause")
async def pause_bulk_job(job_id: str):
    success = bulk_merge_orchestrator.pause_job(job_id)
    if success:
        return {"status": "PAUSE_REQUESTED", "jobId": job_id}
    return JSONResponse(status_code=400, content={"error": f"Job {job_id} cannot be paused"})


@router.post("/jobs/{job_id}/resume")
async def resume_bulk_job(job_id: str):
    try:
        success = bulk_merge_orchestrator.start_job(job_id)
    except PermissionError as pe:
        return JSONResponse(status_code=403, content={"error": str(pe), "code": "APPROVAL_REQUIRED"})
    if success:
        return {"status": "RESUMED", "jobId": job_id}
    return JSONResponse(status_code=400, content={"error": f"Job {job_id} cannot be resumed"})


@router.post("/jobs/{job_id}/cancel")
async def cancel_bulk_job(job_id: str):
    success = bulk_merge_orchestrator.cancel_job(job_id)
    if success:
        return {"status": "CANCELLED", "jobId": job_id}
    return JSONResponse(status_code=400, content={"error": f"Job {job_id} cannot be cancelled"})
