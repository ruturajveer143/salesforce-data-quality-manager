import pytest
import httpx
from unittest.mock import AsyncMock, patch
from app.main import app
from app.core.config import settings
from app.core.security import session_manager
from app.execution.dev_testing import dev_testing_manager
from app.salesforce.oauth import salesforce_oauth_service
from app.salesforce.record_service import salesforce_record_service
from app.salesforce.token_storage import oauth_token_storage, OrgAuthorization


@pytest.mark.anyio
async def test_apply_cleanup_requires_approval_or_explicit_ui_items():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }
    prev_enabled = dev_testing_manager.is_enabled()
    dev_testing_manager.toggle(False)

    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            # Unapproved dict payload without Testing Mode should be rejected 403
            with patch.object(salesforce_oauth_service, "ensure_valid_access_token", new=AsyncMock(return_value="tok")):
                res = await client.post(
                    "/api/resolution/apply-cleanup?sObjectType=Account",
                    json={"items": [{"recordId": "001TEST0000001", "fieldName": "Phone", "proposedValue": "+14155550100"}]},
                    headers=headers
                )
                assert res.status_code == 403
                assert res.json()["code"] == "APPROVAL_REQUIRED"

            # UI array with approved=false items yields 400 No cleanups approved
            with patch.object(salesforce_oauth_service, "ensure_valid_access_token", new=AsyncMock(return_value="tok")):
                res2 = await client.post(
                    "/api/resolution/apply-cleanup?sObjectType=Account",
                    json=[{"recordId": "001TEST0000001", "fieldName": "Phone", "proposedValue": "+14155550100", "approved": False}],
                    headers=headers
                )
                assert res2.status_code == 400
                assert res2.json()["recordsModifiedCount"] == 0
    finally:
        dev_testing_manager.toggle(prev_enabled)


@pytest.mark.anyio
async def test_apply_cleanup_blocks_mock_org():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }
    mock_org = OrgAuthorization("00D900000001SBOX", "https://mock.salesforce.com", "SANDBOX")
    mock_org.is_mock = True

    with patch.object(oauth_token_storage, "get_active_authorization", return_value=mock_org):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            res = await client.post(
                "/api/resolution/apply-cleanup?sObjectType=Account",
                json=[{"recordId": "001MOCK", "fieldName": "Phone", "proposedValue": "+14155550100", "approved": True}],
                headers=headers
            )
            assert res.status_code == 403
            assert res.json()["code"] == "MOCK_ORG_FORBIDDEN"


@pytest.mark.anyio
async def test_apply_cleanup_executes_live_patch_and_rejects_stale():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }

    live_rec_1 = {"Id": "001TESTCLEAN001", "Name": "Acme", "Phone": "415-555-0100"}
    live_rec_2 = {"Id": "001TESTCLEAN002", "Name": "Beta", "Phone": "+14155559999"}

    async def fake_get_record(s_obj, rid, force_refresh=False):
        return {"001TESTCLEAN001": live_rec_1, "001TESTCLEAN002": live_rec_2}.get(rid)

    mock_bulk_update = AsyncMock(return_value={
        "updatedCount": 1,
        "failedCount": 0,
        "batches": 1,
        "results": [{"Id": "001TESTCLEAN001", "success": True, "errors": None}],
    })
    recorded_txs = []

    with (
        patch.object(salesforce_oauth_service, "ensure_valid_access_token", new=AsyncMock(return_value="tok")),
        patch.object(salesforce_record_service, "get_record", side_effect=fake_get_record),
        # Wave 2 (F-4): cleanup writes are batched via sObject Collections, not per-record PATCH.
        patch.object(salesforce_record_service, "update_records_bulk", new=mock_bulk_update),
        patch("app.api.proposals.persistent_audit_store.record_transaction", side_effect=lambda tx: recorded_txs.append(tx)),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            payload = [
                {
                    "recordId": "001TESTCLEAN001",
                    "fieldName": "Phone",
                    "currentValue": "415-555-0100",
                    "proposedValue": "+14155550100",
                    "approved": True
                },
                {
                    "recordId": "001TESTCLEAN002",
                    "fieldName": "Phone",
                    "currentValue": "415-555-0200",  # Stale compared to +14155559999
                    "proposedValue": "+14155550200",
                    "approved": True
                }
            ]
            res = await client.post("/api/resolution/apply-cleanup?sObjectType=Account", json=payload, headers=headers)
            assert res.status_code == 200
            data = res.json()
            assert data["recordsModifiedCount"] == 1
            assert data["fieldUpdatesCount"] == 1
            assert data["staleRejectedCount"] == 1
            assert data["staleRejectedItems"][0]["reason"] == "CURRENT_VALUE_CHANGED"
            assert data["auditLogged"] is True
            assert data["operationId"].startswith("OP-CLEANUP-")
            # Wave 1: one record was written and one rejected as stale, so the operation is partial.
            assert data["status"] == "PARTIALLY_COMPLETED"
            mock_bulk_update.assert_awaited_once_with(
                "Account",
                [{"Id": "001TESTCLEAN001", "fields": {"Phone": "+14155550100"}}],
                max_per_call=200,
            )
