import secrets
import time
from typing import Any, Dict, List, Optional
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from app.database.audit_store import persistent_audit_store
from app.execution.dev_testing import dev_testing_manager
from app.salesforce.soap_merge import salesforce_soap_merge_client
from app.salesforce.token_storage import oauth_token_storage

router = APIRouter(prefix="/api/dev-testing", tags=["Developer Testing Mode"])


class TogglePayload(BaseModel):
    enabled: bool


class DevTestingMergePayload(BaseModel):
    sObjectType: str = "Account"
    clusterId: Optional[str] = None
    scanId: Optional[str] = None
    masterRecordId: str
    secondaryRecordIds: List[str]
    survivingFields: Optional[Dict[str, Any]] = None
    userConfirmed: Any = False


class DevTestingUpdatePayload(BaseModel):
    sObjectType: str = "Account"
    recordId: str
    fields: Dict[str, Any]
    userConfirmed: Any = False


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

    if payload.userConfirmed is not True:
        return JSONResponse(
            status_code=403,
            content={
                "error": "APPROVAL_REQUIRED: Explicit user confirmation (userConfirmed=true) is required even in Developer Testing Mode.",
                "code": "APPROVAL_REQUIRED",
            },
        )

    active = oauth_token_storage.get_active_authorization()
    if not active or not active.org_id:
        return JSONResponse(
            status_code=401,
            content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"},
        )
    if active.is_mock:
        return JSONResponse(
            status_code=403,
            content={"error": "Direct merge execution is forbidden on mock org fixtures", "code": "MOCK_ORG_FORBIDDEN"},
        )

    cluster_id = str(payload.clusterId or "").strip()
    master_id = str(payload.masterRecordId or "").strip()
    victims = list(dict.fromkeys(str(v).strip() for v in (payload.secondaryRecordIds or []) if v and str(v).strip()))
    if not master_id or not victims or master_id in victims:
        return JSONResponse(
            status_code=400,
            content={"error": "Valid masterRecordId and at least one distinct secondaryRecordId are required.", "code": "INVALID_MERGE_REQUEST"},
        )

    # Enforce identical cluster existence & membership verification so /api/dev-testing/merge cannot bypass C-1
    from app.api.proposals import resolve_verified_cluster, validate_cluster_membership
    from app.salesforce.record_service import salesforce_record_service

    canonical_obj = salesforce_record_service.canonicalize_object(payload.sObjectType)
    matched_cluster, err_resp = await resolve_verified_cluster(
        canonical_obj,
        cluster_id,
        str(payload.scanId).strip() if payload.scanId else None,
        active.org_id,
    )
    if err_resp is not None:
        return err_resp
    mem_err = validate_cluster_membership(matched_cluster, cluster_id, master_id, victims)
    if mem_err is not None:
        return mem_err

    org_id = active.org_id
    tx_id = f"TX-DEV-MERGE-{secrets.token_hex(6).upper()}"
    t0 = time.time()

    # Best-effort live pre-merge master snapshot for accurate audit oldValue entries
    live_before: Dict[str, Any] = {}
    if payload.survivingFields:
        try:
            fetched = await salesforce_record_service.get_record(canonical_obj, master_id, force_refresh=True)
            if isinstance(fetched, dict):
                live_before = fetched
        except Exception:
            live_before = {}

    field_changes = [
        {
            "fieldName": k,
            "sourceRecordId": master_id,
            "oldValue": live_before.get(k),
            "newValue": v,
            "isOverride": True,
        }
        for k, v in (payload.survivingFields or {}).items()
    ]

    try:
        res = await salesforce_soap_merge_client.execute_native_merge(
            s_object_type=canonical_obj,
            master_record_id=master_id,
            secondary_record_ids=victims,
            surviving_fields=payload.survivingFields
        )
        duration_ms = int(res.get("durationMs") or ((time.time() - t0) * 1000))
        audit_logged = False
        try:
            persistent_audit_store.record_transaction({
                "transactionId": tx_id,
                "orgId": org_id,
                "sObjectType": res.get("sObjectType") or canonical_obj,
                "masterRecordId": master_id,
                "duplicateRecordIds": list(res.get("mergedRecordIds") or victims),
                "status": res.get("status", "SUCCESS"),
                "source": res.get("source", "SALESFORCE_LIVE"),
                "isMock": bool(res.get("isMock", False)),
                "operationType": "DEV_DIRECT_MERGE",
                "durationMs": duration_ms,
                "fieldChanges": field_changes,
            })
            audit_logged = True
        except Exception:
            audit_logged = False
        return {**res, "transactionId": tx_id, "clusterId": cluster_id, "auditLogged": audit_logged}
    except PermissionError as pe:
        _record_dev_merge_failure(tx_id, org_id, payload, str(pe), int((time.time() - t0) * 1000))
        return JSONResponse(status_code=403, content={"error": str(pe), "transactionId": tx_id})
    except ValueError as ve:
        _record_dev_merge_failure(tx_id, org_id, payload, str(ve), int((time.time() - t0) * 1000))
        return JSONResponse(status_code=400, content={"error": str(ve), "transactionId": tx_id})
    except Exception as e:
        _record_dev_merge_failure(tx_id, org_id, payload, str(e), int((time.time() - t0) * 1000))
        return JSONResponse(status_code=500, content={"error": str(e), "transactionId": tx_id})


def _record_dev_merge_failure(
    tx_id: str,
    org_id: str,
    payload: DevTestingMergePayload,
    error_message: str,
    duration_ms: int,
) -> None:
    try:
        persistent_audit_store.record_transaction({
            "transactionId": tx_id,
            "orgId": org_id,
            "sObjectType": payload.sObjectType,
            "masterRecordId": payload.masterRecordId,
            "duplicateRecordIds": list(payload.secondaryRecordIds or []),
            "status": "FAILED",
            "source": "SALESFORCE_LIVE",
            "isMock": False,
            "operationType": "DEV_DIRECT_MERGE",
            "errorMessage": error_message,
            "durationMs": duration_ms,
            "fieldChanges": [],
        })
    except Exception:
        pass


@router.post("/update-record")
async def direct_update_record(payload: DevTestingUpdatePayload):
    if payload.userConfirmed is not True:
        return JSONResponse(
            status_code=403,
            content={
                "error": "APPROVAL_REQUIRED: Explicit user confirmation (userConfirmed=true) is required for direct record updates.",
                "code": "APPROVAL_REQUIRED",
            },
        )
    try:
        res = await dev_testing_manager.direct_update_record(
            s_object_type=payload.sObjectType,
            record_id=payload.recordId,
            fields=payload.fields
        )
        return res
    except PermissionError as pe:
        return JSONResponse(status_code=403, content={"error": str(pe), "code": "APPROVAL_REQUIRED"})
    except ValueError as ve:
        return JSONResponse(status_code=400, content={"error": str(ve)})
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})
