from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body, Query, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel
from app.audit.remote_sync import salesforce_audit_sync_service
from app.database.audit_store import persistent_audit_store
from app.salesforce.token_storage import oauth_token_storage

router = APIRouter(prefix="/api/audit", tags=["Audit & Sync"])


class PurgePayload(BaseModel):
    retentionDays: Optional[int] = 30


class ReversalPayload(BaseModel):
    transactionId: Optional[str] = None
    sObjectType: Optional[str] = None


@router.get("/transactions")
async def list_audit_transactions(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200, alias="pageSize")
):
    active = oauth_token_storage.get_active_authorization()
    org_id = active.org_id if active else None
    return persistent_audit_store.list_transactions(page, page_size, org_id)


@router.get("/transactions/{tx_id}")
async def get_audit_transaction_detail(tx_id: str):
    active = oauth_token_storage.get_active_authorization()
    org_id = active.org_id if active else None
    tx = persistent_audit_store.get_transaction(tx_id, org_id=org_id)
    if tx:
        return tx
    return JSONResponse(status_code=404, content={"error": f"Transaction {tx_id} not found"})


@router.get("/logs")
async def get_audit_logs():
    active = oauth_token_storage.get_active_authorization()
    org_id = active.org_id if active else None
    events = persistent_audit_store.get_operational_events(org_id)
    return events


@router.api_route("/sync", methods=["GET", "POST"])
async def sync_all_audit():
    return await salesforce_audit_sync_service.sync_all_transactions()


@router.api_route("/sync/{tx_id}", methods=["GET", "POST"])
async def sync_single_audit(tx_id: str):
    return await salesforce_audit_sync_service.sync_single_transaction(tx_id)


@router.get("/sync-status")
async def get_sync_status_endpoint():
    active = oauth_token_storage.get_active_authorization()
    org_id = active.org_id if active else None
    return persistent_audit_store.get_sync_status(org_id=org_id)


@router.get("/export")
async def export_audit_csv():
    active = oauth_token_storage.get_active_authorization()
    org_id = active.org_id if active else None
    csv_data = persistent_audit_store.export_csv(org_id=org_id)
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=salesforce-dqm-merge-audit.csv"}
    )


@router.get("/export-json")
async def export_audit_json_snapshot():
    persistent_audit_store.export_legacy_json_snapshot()
    active = oauth_token_storage.get_active_authorization()
    org_id = active.org_id if active else None
    return persistent_audit_store.list_transactions(page=1, page_size=1000, org_id=org_id)


@router.post("/reversal-preflight")
async def audit_reversal_preflight(payload: Optional[ReversalPayload] = Body(None)):
    return {
        "canReverse": False,
        "reason": "Salesforce native merges cannot be directly reversed via API. Use Data Recovery & Undo Center snapshots to restore previous field values.",
        "recommendedAction": "Navigate to Recovery Center to restore fields from pre-merge snapshots."
    }


@router.post("/purge")
async def purge_audit_logs(payload: Optional[PurgePayload] = Body(None)):
    days = payload.retentionDays if payload else 30
    active = oauth_token_storage.get_active_authorization()
    org_id = active.org_id if active else None
    return persistent_audit_store.purge_audit(days, org_id=org_id)
