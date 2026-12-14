from typing import Optional
from fastapi import APIRouter, Body, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from app.audit.remote_sync import salesforce_audit_sync_service
from app.database.audit_store import persistent_audit_store
from app.salesforce.token_storage import oauth_token_storage

router = APIRouter(prefix="/api/audit", tags=["Audit & Reversal"])


class PurgePayload(BaseModel):
    retentionDays: int = 30


class ReversalPayload(BaseModel):
    transactionId: Optional[str] = None


def _require_active_org_id() -> Optional[str]:
    active = oauth_token_storage.get_active_authorization()
    return active.org_id if (active and active.org_id) else None


def _not_connected_response() -> JSONResponse:
    return JSONResponse(
        status_code=401,
        content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"},
    )


@router.get("/transactions")
async def list_audit_transactions(
    response: Response,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200, alias="pageSize"),
    search: Optional[str] = Query(None),
    s_object_type: Optional[str] = Query(None, alias="sObjectType"),
    status: Optional[str] = Query(None),
    sync_status: Optional[str] = Query(None, alias="syncStatus"),
    start_date: Optional[str] = Query(None, alias="startDate"),
    end_date: Optional[str] = Query(None, alias="endDate"),
    sort_by: Optional[str] = Query("date", alias="sortBy"),
    sort_direction: Optional[str] = Query("desc", alias="sortDirection"),
    response_format: Optional[str] = Query("envelope", alias="format"),
):
    org_id = _require_active_org_id()
    if not org_id:
        return _not_connected_response()
    result = persistent_audit_store.query_transactions_paginated(
        page=page,
        page_size=page_size,
        org_id=org_id,
        search=search,
        s_object_type=s_object_type,
        status=status,
        sync_status=sync_status,
        start_date=start_date,
        end_date=end_date,
        sort_by=sort_by,
        sort_direction=sort_direction,
    )
    response.headers["X-Total-Count"] = str(result.get("totalElements", 0))
    # Backward-compatible flat JSON array mode for legacy API clients via ?format=list
    if (response_format or "").strip().lower() in ("list", "array", "legacy"):
        return result["transactions"]
    return result


@router.get("/transactions/{tx_id}")
async def get_audit_transaction_detail(tx_id: str):
    org_id = _require_active_org_id()
    if not org_id:
        return _not_connected_response()
    tx = persistent_audit_store.get_transaction(tx_id, org_id=org_id)
    if tx:
        return tx
    return JSONResponse(status_code=404, content={"error": f"Transaction {tx_id} not found"})


@router.get("/logs")
async def get_audit_logs():
    org_id = _require_active_org_id()
    if not org_id:
        return _not_connected_response()
    events = persistent_audit_store.get_operational_events(org_id)
    return events


@router.post("/sync")
async def sync_all_audit():
    try:
        res = await salesforce_audit_sync_service.sync_all_transactions()
        if res.get("status") == "NOT_CONFIGURED":
            return JSONResponse(status_code=501, content=res)
        if res.get("status") == "FAILED":
            return JSONResponse(status_code=502, content=res)
        return res
    except PermissionError as pe:
        msg = str(pe)
        if "MOCK_ORG_FORBIDDEN" in msg:
            return JSONResponse(status_code=403, content={"error": msg, "code": "MOCK_ORG_FORBIDDEN", "success": False})
        code = "AUTH_EXPIRED" if "AUTH_EXPIRED" in msg else "NOT_CONNECTED"
        return JSONResponse(status_code=401, content={"error": msg, "code": code, "success": False})
    except ValueError as ve:
        return JSONResponse(status_code=400, content={"error": str(ve), "success": False})


@router.post("/sync/{tx_id}")
async def sync_single_audit(tx_id: str):
    try:
        res = await salesforce_audit_sync_service.sync_single_transaction(tx_id)
        if res.get("status") == "NOT_CONFIGURED":
            return JSONResponse(status_code=501, content=res)
        if res.get("status") == "FAILED":
            return JSONResponse(status_code=502, content=res)
        return res
    except KeyError:
        return JSONResponse(status_code=404, content={"error": f"Transaction {tx_id} not found", "success": False})
    except PermissionError as pe:
        msg = str(pe)
        if "MOCK_ORG_FORBIDDEN" in msg:
            return JSONResponse(status_code=403, content={"error": msg, "code": "MOCK_ORG_FORBIDDEN", "success": False})
        code = "AUTH_EXPIRED" if "AUTH_EXPIRED" in msg else "NOT_CONNECTED"
        return JSONResponse(status_code=401, content={"error": msg, "code": code, "success": False})
    except ValueError as ve:
        return JSONResponse(status_code=400, content={"error": str(ve), "success": False})


@router.get("/sync-status")
async def get_sync_status_endpoint():
    active = oauth_token_storage.get_active_authorization()
    if not active or not active.org_id:
        return {
            "totalTransactions": 0,
            "syncedToSalesforce": 0,
            "pendingSync": 0,
            "syncedCount": 0,
            "pendingCount": 0,
            "salesforceConnected": False,
            "remoteSyncConfigured": False,
        }
    sf_connected = bool(
        not active.is_mock
        and (active.has_valid_access_token() or active.has_refresh_token())
        and active.token_status != "EXPIRED"
    )
    status_data = persistent_audit_store.get_sync_status(org_id=active.org_id, salesforce_connected=sf_connected)
    try:
        status_data["remoteSyncConfigured"] = bool(salesforce_audit_sync_service.get_configured_audit_object())
    except ValueError:
        status_data["remoteSyncConfigured"] = False
    return status_data


@router.get("/export")
async def export_audit_csv(export_type: Optional[str] = Query("merge", alias="type")):
    org_id = _require_active_org_id()
    if not org_id:
        return _not_connected_response()
    if (export_type or "").strip().lower() == "operational":
        csv_data = persistent_audit_store.export_operational_events_csv(org_id=org_id)
        filename = "salesforce-dqm-operational-events.csv"
    else:
        csv_data = persistent_audit_store.export_csv(org_id=org_id)
        filename = "salesforce-dqm-merge-audit.csv"
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


@router.get("/export-json")
async def export_audit_json_snapshot():
    org_id = _require_active_org_id()
    if not org_id:
        return _not_connected_response()
    persistent_audit_store.export_legacy_json_snapshot()
    return persistent_audit_store.list_transactions(page=1, page_size=1000, org_id=org_id)


@router.post("/reversal-preflight")
async def audit_reversal_preflight(payload: Optional[ReversalPayload] = Body(None)):
    return {
        "canReverse": False,
        "reason": "Salesforce native merges cannot be directly reversed via API. Use Data Recovery & Undo Center snapshots to restore previous field values.",
        "recommendedAction": "Navigate to Recovery Center to restore fields from pre-merge snapshots."
    }


AUDIT_RETENTION_FLOOR_DAYS = 7


async def _snapshot_before_audit_cleanup(org_id: str, days: int) -> dict:
    """
    Finding B-7: audit cleanup is itself destructive, so it snapshots the rows it is about to
    destroy (exactly like a merge does) before the DELETE runs.
    """
    from app.recovery.snapshot_service import snapshot_service

    try:
        rows = persistent_audit_store.list_transactions(page=1, page_size=5000, org_id=org_id)
        if isinstance(rows, dict):
            rows = rows.get("items") or rows.get("transactions") or []
        records = [dict(r) for r in (rows or []) if isinstance(r, dict)]
        if not records:
            return {"snapshotId": None, "recordCount": 0, "skipped": "no_audit_rows"}
        snap = snapshot_service.create_snapshot(
            org_id=org_id,
            s_object_type="AuditLog",
            name=f"Audit Log Pre-Cleanup Snapshot (retention {days}d)",
            records=records,
        )
        return {"snapshotId": snap.get("snapshotId"), "recordCount": snap.get("recordCount", len(records))}
    except Exception as exc:  # noqa: BLE001 - a failed snapshot must abort the purge
        return {"error": str(exc)}


@router.post("/purge")
async def purge_audit_logs(payload: Optional[PurgePayload] = Body(None)):
    org_id = _require_active_org_id()
    if not org_id:
        return _not_connected_response()
    days = payload.retentionDays if payload else 30
    try:
        days = int(days)
    except (TypeError, ValueError):
        return JSONResponse(
            status_code=422,
            content={"error": "retentionDays must be an integer number of days", "code": "INVALID_RETENTION"},
        )
    # Finding B-7: hard retention floor. Audit evidence must survive at least a week so a mistaken
    # or malicious purge can never erase the record of a merge inside the same review cycle.
    if days < AUDIT_RETENTION_FLOOR_DAYS:
        return JSONResponse(
            status_code=422,
            content={
                "error": (
                    f"retentionDays must be at least {AUDIT_RETENTION_FLOOR_DAYS}. "
                    f"Received {days}."
                ),
                "code": "RETENTION_BELOW_FLOOR",
                "minimumRetentionDays": AUDIT_RETENTION_FLOOR_DAYS,
            },
        )

    snapshot_info = await _snapshot_before_audit_cleanup(org_id, days)
    if snapshot_info.get("error"):
        return JSONResponse(
            status_code=500,
            content={
                "error": f"Aborting audit purge: pre-cleanup snapshot failed ({snapshot_info['error']})",
                "code": "SNAPSHOT_FAILED",
            },
        )

    result = persistent_audit_store.purge_audit(days, org_id=org_id)
    result["retentionDays"] = days
    result["preCleanupSnapshotId"] = snapshot_info.get("snapshotId")
    result["preCleanupSnapshotRecordCount"] = snapshot_info.get("recordCount", 0)
    return result
