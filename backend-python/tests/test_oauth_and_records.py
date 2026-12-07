import pytest
import httpx
from app.main import app
from app.core.config import settings
from app.core.security import session_manager


@pytest.mark.anyio
async def test_oauth_status_and_orgs():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        # 1. OAuth status
        res_status = await client.get("/api/oauth/status", headers=headers)
        assert res_status.status_code == 200
        data = res_status.json()
        assert "connected" in data
        assert "orgId" in data
        assert data["orgId"] == "00Dak000018GKPAEA4"
        assert data["environment"] == "DEVELOPER"

        # 2. Orgs list
        res_orgs = await client.get("/api/oauth/orgs", headers=headers)
        assert res_orgs.status_code == 200
        orgs = res_orgs.json()
        assert isinstance(orgs, list)
        assert len(orgs) >= 1
        dev_org = next((o for o in orgs if o["orgId"] == "00Dak000018GKPAEA4"), None)
        assert dev_org is not None
        assert dev_org["environment"] == "DEVELOPER"
        assert dev_org["isCurrent"] is True


@pytest.mark.anyio
async def test_org_detection_and_context():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        # Detect active org by domain
        res_detect = await client.post(
            "/api/context/detect-org",
            json={
                "hostname": "orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com",
                "detectedOrgId": "00Dak000018GKPAEA4"
            },
            headers=headers
        )
        assert res_detect.status_code == 200
        detect_data = res_detect.json()
        assert detect_data["status"] == "CONNECTED"
        assert detect_data["orgId"] == "00Dak000018GKPAEA4"
        assert detect_data["environment"] == "DEVELOPER"

        # Active org context
        res_active = await client.get("/api/context/active-org", headers=headers)
        assert res_active.status_code == 200
        act_data = res_active.json()
        assert act_data["orgId"] == "00Dak000018GKPAEA4"
        assert act_data["environment"] == "DEVELOPER"
        assert act_data["isSandbox"] is False


@pytest.mark.anyio
async def test_mock_org_fixtures_lifecycle():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        # 1. Get mock fixtures
        res_fixtures = await client.get("/api/fixtures/mock-orgs", headers=headers)
        assert res_fixtures.status_code == 200
        fixtures = res_fixtures.json()
        assert len(fixtures) == 2

        # 2. Load mock fixtures
        res_load = await client.post("/api/fixtures/mock-orgs/load", headers=headers)
        assert res_load.status_code == 200
        load_data = res_load.json()
        assert load_data["status"] == "MOCK_FIXTURES_LOADED"
        assert load_data["activeOrg"]["isMock"] is True

        # 3. Unload mock fixtures and verify live org restored
        res_unload = await client.post("/api/fixtures/mock-orgs/unload", headers=headers)
        assert res_unload.status_code == 200
        unload_data = res_unload.json()
        assert unload_data["status"] == "MOCK_FIXTURES_UNLOADED"
        assert unload_data["activeOrg"]["orgId"] == "00Dak000018GKPAEA4"
        assert unload_data["activeOrg"]["isMock"] is False


@pytest.mark.anyio
async def test_salesforce_objects_and_describe():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        # Supported objects context
        res_supp = await client.get("/api/context/supported-objects", headers=headers)
        assert res_supp.status_code == 200
        supp = res_supp.json()
        assert "Account" in supp
        assert "Contact" in supp
        assert "Lead" in supp

        # Objects list
        res_objs = await client.get("/api/salesforce/objects", headers=headers)
        assert res_objs.status_code == 200
        objs = res_objs.json()
        assert len(objs) >= 3

        # Describe Account
        res_desc = await client.get("/api/salesforce/describe/Account", headers=headers)
        assert res_desc.status_code == 200
        desc = res_desc.json()
        assert desc["name"] == "Account"
        assert "fields" in desc
        assert len(desc["fields"]) > 0


@pytest.mark.anyio
async def test_detect_org_authorization_required_and_expired_oauth_and_cache_isolation():
    from app.salesforce.token_storage import OrgAuthorization, oauth_token_storage
    from app.salesforce.record_service import salesforce_record_service

    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }

    temp_prod_id = "00D000000009999AAA"
    temp_sbox_id = "00D000000008888BBB"
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            # 1. Unknown/unauthorized Salesforce tab must NEVER bypass OAuth
            res_unauth = await client.post(
                "/api/context/detect-org",
                json={"hostname": "unauth-org.my.salesforce.com", "detectedOrgId": "00D000000007777CCC"},
                headers=headers,
            )
            assert res_unauth.status_code == 200
            unauth_data = res_unauth.json()
            assert unauth_data["authorized"] is False
            assert unauth_data["status"] == "AUTHORIZATION_REQUIRED"

            # 2. Expired/revoked OAuth org surfaces CONNECTION_EXPIRED cleanly
            exp_org = OrgAuthorization(temp_prod_id, "https://expired-co.my.salesforce.com", "PRODUCTION")
            exp_org.org_name = "Expired Corp"
            exp_org.token_status = "EXPIRED"
            exp_org.last_oauth_error = "expired access/refresh token"
            oauth_token_storage.authorized_orgs[temp_prod_id] = exp_org

            res_exp = await client.post(
                "/api/context/detect-org",
                json={"hostname": "expired-co.my.salesforce.com", "detectedOrgId": temp_prod_id},
                headers=headers,
            )
            assert res_exp.status_code == 200
            exp_data = res_exp.json()
            assert exp_data["status"] == "CONNECTION_EXPIRED"
            assert exp_data["authorized"] is False

            oauth_token_storage.set_active_org_id(temp_prod_id)
            res_oauth_exp = await client.get("/api/oauth/status", headers=headers)
            assert res_oauth_exp.status_code == 200
            assert res_oauth_exp.json()["status"] == "CONNECTION_EXPIRED"
            assert res_oauth_exp.json()["connected"] is False

            # 3. Per-org cache isolation between Production and Sandbox
            sbox_org = OrgAuthorization(temp_sbox_id, "https://sbx-co--dev.sandbox.my.salesforce.com", "SANDBOX")
            oauth_token_storage.authorized_orgs[temp_sbox_id] = sbox_org
            salesforce_record_service.set_cached_records("Account", [{"Id": "001PROD1", "Name": "Prod Co"}], org_id=temp_prod_id)
            salesforce_record_service.set_cached_records("Account", [{"Id": "001SBOX1", "Name": "Sbox Co"}], org_id=temp_sbox_id)
            assert salesforce_record_service.get_cached_records("Account", org_id=temp_prod_id)[0]["Id"] == "001PROD1"
            assert salesforce_record_service.get_cached_records("Account", org_id=temp_sbox_id)[0]["Id"] == "001SBOX1"
    finally:
        oauth_token_storage.authorized_orgs.pop(temp_prod_id, None)
        oauth_token_storage.authorized_orgs.pop(temp_sbox_id, None)
        salesforce_record_service.clear_cache(org_id=temp_prod_id)
        salesforce_record_service.clear_cache(org_id=temp_sbox_id)
        oauth_token_storage.set_active_org_id("00Dak000018GKPAEA4")

