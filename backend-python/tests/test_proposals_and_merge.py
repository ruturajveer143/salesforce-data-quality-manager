import pytest
import httpx
from app.main import app
from app.core.config import settings
from app.core.security import session_manager
from app.execution.dev_testing import dev_testing_manager


@pytest.mark.anyio
async def test_proposal_lifecycle_and_approval():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        # 1. Generate proposals
        res_gen = await client.post("/api/proposals/generate?sObjectType=Account", headers=headers)
        assert res_gen.status_code == 200
        gen_data = res_gen.json()
        assert gen_data["generatedCount"] >= 1

        # 2. Get proposals summary
        res_sum = await client.get("/api/proposals/summary", headers=headers)
        assert res_sum.status_code == 200
        sum_data = res_sum.json()
        assert sum_data["totalProposals"] >= 1
        assert sum_data["pendingReview"] >= 1

        # 3. List proposals
        res_list = await client.get("/api/proposals?pageSize=5", headers=headers)
        assert res_list.status_code == 200
        props = res_list.json()
        assert len(props) >= 1
        p1 = props[0]
        prop_id = p1["proposalId"]

        # 4. Preflight
        res_pre = await client.post(f"/api/proposals/{prop_id}/preflight", headers=headers)
        assert res_pre.status_code == 200
        pre_data = res_pre.json()
        assert pre_data["pass"] is True

        # 5. Approve proposal
        res_app = await client.post(
            f"/api/proposals/{prop_id}/approve",
            json={"userNotes": "Approved by automated test"},
            headers=headers
        )
        assert res_app.status_code == 200
        assert res_app.json()["status"] == "APPROVED"


@pytest.mark.anyio
async def test_resolution_merge_proposal_with_overrides():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        res = await client.post(
            "/api/resolution/merge-proposal",
            json={
                "sObjectType": "Account",
                "clusterId": "DUP-CLUSTER-001",
                "masterRecordId": "0018W000024fQoGQAU",
                "userOverrides": {"Website": "https://custom-override.com"}
            },
            headers=headers
        )
        assert res.status_code == 200
        data = res.json()
        assert data["masterRecordId"] == "0018W000024fQoGQAU"
        assert data["survivingFields"]["Website"] == "https://custom-override.com"


@pytest.mark.anyio
async def test_dev_testing_mode_and_approval_gate():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        # 1. Dev testing status
        res_stat = await client.get("/api/dev-testing/status", headers=headers)
        assert res_stat.status_code == 200
        stat_data = res_stat.json()
        assert "enabled" in stat_data
        assert "canEnable" in stat_data
        assert stat_data["canEnable"] is True

        # 2. Toggle OFF to test approval gate
        await client.post("/api/dev-testing/toggle", json={"enabled": False}, headers=headers)
        assert dev_testing_manager.is_enabled() is False

        # Attempting unapproved merge should return 403 APPROVAL_REQUIRED
        res_blocked = await client.post(
            "/api/resolution/execute-merge",
            json={
                "sObjectType": "Account",
                "masterRecordId": "0018W000024fQoGQAU",
                "secondaryRecordIds": ["0018W000024fQoHQAU"]
            },
            headers=headers
        )
        assert res_blocked.status_code == 403
        assert res_blocked.json()["code"] == "APPROVAL_REQUIRED"

        # 3. Toggle ON and verify
        res_on = await client.post("/api/dev-testing/toggle", json={"enabled": True}, headers=headers)
        assert res_on.status_code == 200
        assert dev_testing_manager.is_enabled() is True
