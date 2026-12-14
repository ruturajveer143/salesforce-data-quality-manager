from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from app.api.duplicates import _ensure_object_scanned
from app.recovery.restore_service import data_recovery_service
from app.recovery.snapshot_service import snapshot_service
from app.salesforce.record_service import salesforce_record_service
from app.salesforce.token_storage import oauth_token_storage

router = APIRouter(prefix="/api/recovery", tags=["Data Recovery & Snapshots"])


class CreateSnapshotPayload(BaseModel):
    sObjectType: Optional[str] = "Account"
    name: Optional[str] = None
    selectedFields: Optional[List[str]] = None


class CompareSnapshotPayload(BaseModel):
    snapshotId: str


class PreviewRecoveryPayload(BaseModel):
    snapshotId: str
    selectedRestorations: Optional[List[Dict[str, Any]]] = None
    selectedRecordIds: Optional[List[str]] = None


class ExecuteRecoveryPayload(BaseModel):
    snapshotId: str
    selectedRestorations: List[Dict[str, Any]]
    userConfirmed: Any = False


def _require_active_org_id() -> Optional[str]:
    active = oauth_token_storage.get_active_authorization()
    return active.org_id if (active and active.org_id) else None


def _not_connected_response() -> JSONResponse:
    return JSONResponse(
        status_code=401,
        content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED", "success": False},
    )


@router.post("/snapshots", status_code=201)
async def create_snapshot_endpoint(payload: CreateSnapshotPayload):
    org_id = _require_active_org_id()
    if not org_id:
        return _not_connected_response()
    s_obj = payload.sObjectType or "Account"

    # Fetch live records to snapshot
    scanned = await _ensure_object_scanned(s_obj)
    records = scanned.get("records") or salesforce_record_service.get_cached_records(s_obj, org_id=org_id)

    snap = snapshot_service.create_snapshot(
        org_id=org_id,
        s_object_type=s_obj,
        name=payload.name,
        selected_fields=payload.selectedFields,
        records=records
    )
    return snap


@router.get("/snapshots")
async def list_snapshots_endpoint(s_object_type: Optional[str] = Query(None, alias="sObjectType")):
    org_id = _require_active_org_id()
    if not org_id:
        return _not_connected_response()
    return snapshot_service.list_snapshots(org_id, s_object_type)


@router.get("/snapshots/{snapshot_id}")
async def get_snapshot_endpoint(snapshot_id: str):
    org_id = _require_active_org_id()
    if not org_id:
        return _not_connected_response()
    snap = snapshot_service.get_snapshot(org_id, snapshot_id)
    if snap:
        return snap
    return JSONResponse(status_code=404, content={"error": f"Snapshot {snapshot_id} not found"})


@router.delete("/snapshots/{snapshot_id}")
async def delete_snapshot_endpoint(snapshot_id: str):
    org_id = _require_active_org_id()
    if not org_id:
        return _not_connected_response()
    success = snapshot_service.delete_snapshot(org_id, snapshot_id)
    if success:
        return {"status": "DELETED", "snapshotId": snapshot_id}
    return JSONResponse(status_code=404, content={"error": f"Snapshot {snapshot_id} not found"})


@router.post("/compare")
async def compare_snapshot_endpoint(payload: CompareSnapshotPayload):
    org_id = _require_active_org_id()
    if not org_id:
        return _not_connected_response()
    try:
        diff_res = await data_recovery_service.compare_snapshot_against_live(org_id, payload.snapshotId)
        return diff_res
    except KeyError as ke:
        return JSONResponse(status_code=404, content={"error": str(ke)})
    except Exception as e:
        return JSONResponse(status_code=502, content={"error": str(e), "code": "SALESFORCE_QUERY_FAILED"})


@router.post("/preview")
async def preview_recovery_endpoint(payload: PreviewRecoveryPayload):
    org_id = _require_active_org_id()
    if not org_id:
        return _not_connected_response()
    try:
        return await data_recovery_service.preview_recovery_plan(
            org_id=org_id,
            snapshot_id=payload.snapshotId,
            selected_restorations=payload.selectedRestorations,
            selected_record_ids=payload.selectedRecordIds,
        )
    except KeyError:
        return JSONResponse(status_code=404, content={"error": f"Snapshot {payload.snapshotId} not found"})


@router.post("/execute")
async def execute_recovery_endpoint(payload: ExecuteRecoveryPayload):
    if payload.userConfirmed is not True:
        return JSONResponse(
            status_code=403,
            content={
                "error": "APPROVAL_REQUIRED: Explicit user confirmation (userConfirmed=true) is required to execute recovery updates.",
                "code": "APPROVAL_REQUIRED",
                "success": False,
            },
        )
    active = oauth_token_storage.get_active_authorization()
    if not active or not active.org_id:
        return _not_connected_response()
    if active.is_mock:
        return JSONResponse(
            status_code=403,
            content={
                "error": "Recovery execution is forbidden on mock org fixtures",
                "code": "MOCK_ORG_FORBIDDEN",
                "success": False,
            },
        )
    try:
        res = await data_recovery_service.execute_recovery_plan(
            org_id=active.org_id,
            snapshot_id=payload.snapshotId,
            selected_restorations=payload.selectedRestorations
        )
        if res.get("status") == "FAILED":
            return JSONResponse(
                status_code=422,
                content={**res, "error": res.get("message") or "All recovery restoration items failed"},
            )
        return res
    except KeyError as ke:
        return JSONResponse(status_code=404, content={"error": str(ke), "success": False})
    except PermissionError as pe:
        code = "MOCK_ORG_FORBIDDEN" if "MOCK_ORG_FORBIDDEN" in str(pe) else "APPROVAL_REQUIRED"
        return JSONResponse(status_code=403, content={"error": str(pe), "code": code, "success": False})
    except ValueError as ve:
        return JSONResponse(status_code=400, content={"error": str(ve), "success": False})
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e), "success": False})
