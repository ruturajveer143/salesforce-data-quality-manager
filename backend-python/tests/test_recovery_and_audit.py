import pytest
import httpx
from app.main import app
from app.core.config import settings
from app.core.security import session_manager
from app.audit.pseudonymizer import audit_secret_manager
from app.database.audit_store import persistent_audit_store


def test_hmac_pseudonymization():
    h1 = audit_secret_manager.compute_hmac_hex("0018W000024fQoGQAU")
    h2 = audit_secret_manager.compute_hmac_hex("0018W000024fQoGQAU")
    assert h1 == h2
    assert h1.startswith("v1:")
    assert len(h1) == 19  # v1: + 16 hex chars

    # Different ID produces different hash
    h3 = audit_secret_manager.compute_hmac_hex("0018W000024fQoHQAU")
    assert h1 != h3


@pytest.mark.anyio
async def test_snapshots_and_recovery_endpoints():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        # 1. Create snapshot
        res_create = await client.post(
            "/api/recovery/snapshots",
            json={"sObjectType": "Account", "name": "PyTest Unit Snapshot"},
            headers=headers
        )
        assert res_create.status_code == 201
        snap_data = res_create.json()
        assert "snapshotId" in snap_data
        snap_id = snap_data["snapshotId"]
        assert snap_data["recordCount"] >= 1

        # 2. List snapshots
        res_list = await client.get("/api/recovery/snapshots?sObjectType=Account", headers=headers)
        assert res_list.status_code == 200
        snaps = res_list.json()
        assert any(s["snapshotId"] == snap_id for s in snaps)

        # 3. Get snapshot detail
        res_get = await client.get(f"/api/recovery/snapshots/{snap_id}", headers=headers)
        assert res_get.status_code == 200
        detail = res_get.json()
        assert detail["snapshotId"] == snap_id
        assert "records" in detail

        # 4. Compare snapshot
        res_comp = await client.post(
            "/api/recovery/compare",
            json={"snapshotId": snap_id},
            headers=headers
        )
        assert res_comp.status_code == 200
        comp_data = res_comp.json()
        assert "diffs" in comp_data

        # 5. Delete snapshot
        res_del = await client.delete(f"/api/recovery/snapshots/{snap_id}", headers=headers)
        assert res_del.status_code == 200
        assert res_del.json()["status"] == "DELETED"


@pytest.mark.anyio
async def test_audit_transactions_and_sync():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }

    # Record test transaction
    test_tx = {
        "transactionId": "TX-TEST-0001",
        "orgId": "00Dak000018GKPAEA4",
        "sObjectType": "Account",
        "masterRecordId": "0018W000024fQoGQAU",
        "duplicateRecordIds": ["0018W000024fQoHQAU"],
        "status": "SUCCESS",
        "source": "SALESFORCE_LIVE",
        "isMock": False,
        "salesforceSyncStatus": "NOT_SYNCED",
        "durationMs": 180,
        "createdAt": "2026-11-27T09:00:00Z",
        "fieldChanges": [
            {"fieldName": "Website", "oldValue": None, "newValue": "https://acmeglobal.com", "sourceRecordId": "0018W000024fQoHQAU", "isOverride": False}
        ]
    }
    persistent_audit_store.record_transaction(test_tx)

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        # 1. List transactions
        res_txs = await client.get("/api/audit/transactions", headers=headers)
        assert res_txs.status_code == 200
        txs = res_txs.json()
        assert len(txs) >= 1

        # 2. Detail transaction
        res_det = await client.get("/api/audit/transactions/TX-TEST-0001", headers=headers)
        assert res_det.status_code == 200
        det = res_det.json()
        assert det["transactionId"] == "TX-TEST-0001"
        assert len(det["fieldChanges"]) >= 1

        # 3. Operational logs
        res_logs = await client.get("/api/audit/logs", headers=headers)
        assert res_logs.status_code == 200
        logs = res_logs.json()
        assert len(logs) >= 1
        assert any(l["operationId"] == "TX-TEST-0001" for l in logs)

        # 4. Sync single transaction
        res_sync_single = await client.post("/api/audit/sync/TX-TEST-0001", headers=headers)
        assert res_sync_single.status_code == 200
        sync_data = res_sync_single.json()
        assert sync_data["status"] == "SYNCED"
        assert "remoteLogId" in sync_data

        # 5. Sync all
        res_sync_all = await client.post("/api/audit/sync", headers=headers)
        assert res_sync_all.status_code == 200

        # 6. Sync status
        res_sync_stat = await client.get("/api/audit/sync-status", headers=headers)
        assert res_sync_stat.status_code == 200
        stat = res_sync_stat.json()
        assert stat["syncedToSalesforce"] >= 1

        # 7. CSV Export
        res_export = await client.get("/api/audit/export", headers=headers)
        assert res_export.status_code == 200
        assert "text/csv" in res_export.headers["content-type"]
        assert "TransactionId" in res_export.text
