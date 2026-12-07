from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from app.execution.dev_testing import dev_testing_manager
from app.salesforce.soap_merge import salesforce_soap_merge_client

router = APIRouter(prefix="/api/dev-testing", tags=["Developer Testing Mode"])


class TogglePayload(BaseModel):
    enabled: bool


class DevTestingMergePayload(BaseModel):
    sObjectType: str = "Account"
    masterRecordId: str
    secondaryRecordIds: List[str]
    survivingFields: Optional[Dict[str, Any]] = None


class DevTestingUpdatePayload(BaseModel):
    sObjectType: str = "Account"
    recordId: str
    fields: Dict[str, Any]


@router.get("/status")
async def get_dev_testing_status():
    return dev_testing_manager.get_status()


@router.post("/toggle")
async def toggle_dev_testing(payload: TogglePayload):
    try:
        res = dev_testing_manager.toggle(payload.enabled)
        return res
    except ValueError as ve:
        return JSONResponse(status_code=403, content={"error": str(ve)})


@router.post("/merge")
async def execute_direct_dev_merge(payload: DevTestingMergePayload):
    if not dev_testing_manager.is_enabled():
        return JSONResponse(
            status_code=403,
            content={"error": "Developer Testing Mode must be active to perform direct merges", "code": "APPROVAL_REQUIRED"}
        )

    try:
        res = await salesforce_soap_merge_client.execute_native_merge(
            s_object_type=payload.sObjectType,
            master_record_id=payload.masterRecordId,
            secondary_record_ids=payload.secondaryRecordIds,
            surviving_fields=payload.survivingFields
        )
        return res
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@router.post("/update-record")
async def direct_update_record(payload: DevTestingUpdatePayload):
    try:
        res = await dev_testing_manager.direct_update_record(
            s_object_type=payload.sObjectType,
            record_id=payload.recordId,
            fields=payload.fields
        )
        return res
    except PermissionError as pe:
        return JSONResponse(status_code=403, content={"error": str(pe), "code": "APPROVAL_REQUIRED"})
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})
