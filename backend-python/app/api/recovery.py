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
    selectedRecordIds: Optional[List[str]] = None


class ExecuteRecoveryPayload(BaseModel):
    snapshotId: str
    selectedRestorations: List[Dict[str, Any]]
    userConfirmed: Optional[bool] = True


def _get_active_org_id() -> str:
    active = oauth_token_storage.get_active_authorization()
    return active.org_id if active else "00Dak000018GKPAEA4"


@router.post("/snapshots", status_code=201)
async def create_snapshot_endpoint(payload: CreateSnapshotPayload):
    org_id = _get_active_org_id()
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
    org_id = _get_active_org_id()
    return snapshot_service.list_snapshots(org_id, s_object_type)


@router.get("/snapshots/{snapshot_id}")
async def get_snapshot_endpoint(snapshot_id: str):
    org_id = _get_active_org_id()
    snap = snapshot_service.get_snapshot(org_id, snapshot_id)
    if snap:
        return snap
    return JSONResponse(status_code=404, content={"error": f"Snapshot {snapshot_id} not found"})


@router.delete("/snapshots/{snapshot_id}")
async def delete_snapshot_endpoint(snapshot_id: str):
    org_id = _get_active_org_id()
    success = snapshot_service.delete_snapshot(org_id, snapshot_id)
    if success:
        return {"status": "DELETED", "snapshotId": snapshot_id}
    return JSONResponse(status_code=404, content={"error": f"Snapshot {snapshot_id} not found"})


@router.post("/compare")
async def compare_snapshot_endpoint(payload: CompareSnapshotPayload):
    org_id = _get_active_org_id()
    try:
        diff_res = await data_recovery_service.compare_snapshot_against_live(org_id, payload.snapshotId)
        return diff_res
    except KeyError as ke:
        return JSONResponse(status_code=404, content={"error": str(ke)})
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@router.post("/preview")
async def preview_recovery_endpoint(payload: PreviewRecoveryPayload):
    org_id = _get_active_org_id()
    snap = snapshot_service.get_snapshot(org_id, payload.snapshotId)
    if not snap:
        return JSONResponse(status_code=404, content={"error": f"Snapshot {payload.snapshotId} not found"})

    selected_ids = set(payload.selectedRecordIds or [])
    records = snap.get("records", [])
    if selected_ids:
        records = [r for r in records if r.get("Id") in selected_ids]

    return {
        "snapshotId": payload.snapshotId,
        "sObjectType": snap.get("sObjectType"),
        "plannedRestorationsCount": len(records),
        "records": records
    }


@router.post("/execute")
async def execute_recovery_endpoint(payload: ExecuteRecoveryPayload):
    org_id = _get_active_org_id()
    try:
        res = await data_recovery_service.execute_recovery_plan(
            org_id=org_id,
            snapshot_id=payload.snapshotId,
            selected_restorations=payload.selectedRestorations
        )
        return res
    except KeyError as ke:
        return JSONResponse(status_code=404, content={"error": str(ke)})
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})
