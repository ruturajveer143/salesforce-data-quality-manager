from typing import Dict, List, Optional
from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from app.salesforce.oauth import OAuthConfig, salesforce_oauth_service
from app.salesforce.org_manager import multi_org_manager
from app.salesforce.token_storage import OAuthKeystoreError, oauth_token_storage

router = APIRouter(tags=["OAuth & Multi-Org"])


class OAuthConfigPayload(BaseModel):
    clientId: Optional[str] = None
    loginEnv: Optional[str] = "PRODUCTION"
    redirectUri: Optional[str] = OAuthConfig.DEFAULT_REDIRECT_URI
    scopes: Optional[str] = OAuthConfig.DEFAULT_SCOPES


class OAuthInitiatePayload(BaseModel):
    environment: Optional[str] = None
    clientId: Optional[str] = None
    redirectUri: Optional[str] = None


class OAuthCallbackPayload(BaseModel):
    transactionId: str
    state: str
    code: str
    redirectUri: Optional[str] = None


class SwitchOrgPayload(BaseModel):
    orgId: str


class DetectOrgPayload(BaseModel):
    hostname: Optional[str] = None
    origin: Optional[str] = None
    environment: Optional[str] = None
    myDomain: Optional[str] = None
    detectedOrgId: Optional[str] = None


@router.get("/api/oauth/config")
async def get_oauth_config():
    cfg = salesforce_oauth_service.config
    return {
        "clientId": cfg.client_id,
        "loginEnv": cfg.login_env,
        "redirectUri": cfg.redirect_uri,
        "scopes": cfg.scopes
    }


@router.post("/api/oauth/config")
async def save_oauth_config(payload: OAuthConfigPayload):
    cfg = salesforce_oauth_service.config
    if payload.clientId is not None:
        cfg.client_id = payload.clientId.strip()
    if payload.loginEnv is not None:
        cfg.login_env = payload.loginEnv.strip()
    if payload.redirectUri is not None:
        cfg.redirect_uri = payload.redirectUri.strip()
    if payload.scopes is not None:
        cfg.scopes = payload.scopes.strip()
    cfg.save_configuration()
    return {"success": True, "message": "OAuth configuration saved successfully"}


@router.get("/api/oauth/status")
async def get_oauth_status():
    active = oauth_token_storage.get_active_authorization()
    if active:
        if not active.is_mock and not active.has_valid_access_token() and active.has_refresh_token() and active.token_status != "EXPIRED":
            await salesforce_oauth_service.ensure_valid_access_token(active.org_id)

        name = active.org_name
        if not name:
            name = "[FIXTURE] " + active.environment if active.is_mock else "Salesforce Org"

        if active.token_status == "EXPIRED" and not active.has_valid_access_token():
            return {
                "status": "CONNECTION_EXPIRED",
                "connected": False,
                "orgId": active.org_id,
                "orgName": name,
                "environment": active.environment,
                "instanceUrl": active.instance_url,
                "verifiedApiVersion": active.verified_api_version,
                "isMock": active.is_mock,
                "isFixture": active.is_mock,
                "hasValidAccessToken": False,
                "hasRefreshToken": active.has_refresh_token(),
                "oauthError": active.last_oauth_error or "Saved Salesforce OAuth credentials expired or were revoked. Please reconnect.",
                "connectedSince": active.connected_since,
            }

        is_conn = active.has_valid_access_token() or active.has_refresh_token()
        keystore_err = getattr(oauth_token_storage, "keystore_error", None)
        return {
            "status": "CONNECTED" if is_conn else "CONNECTION_EXPIRED",
            "connected": is_conn,
            "orgId": active.org_id,
            "orgName": name,
            "environment": active.environment,
            "organizationType": getattr(active, "organization_type", "") or None,
            "isSandbox": getattr(active, "is_sandbox", None),
            "instanceUrl": active.instance_url,
            "verifiedApiVersion": active.verified_api_version,
            "isMock": active.is_mock,
            "isFixture": active.is_mock,
            "hasValidAccessToken": active.has_valid_access_token(),
            "hasRefreshToken": active.has_refresh_token(),
            "oauthError": active.last_oauth_error or keystore_err,
            "keystoreError": keystore_err,
            "keystoreMode": getattr(oauth_token_storage, "keystore_mode", "UNKNOWN"),
            "connectedSince": active.connected_since
        }
    keystore_err = getattr(oauth_token_storage, "keystore_error", None)
    return {
        "status": "DISCONNECTED",
        "connected": False,
        "orgId": None,
        "orgName": None,
        "environment": "DISCONNECTED",
        "instanceUrl": None,
        "isMock": False,
        "isFixture": False,
        "keystoreError": keystore_err,
        "keystoreMode": getattr(oauth_token_storage, "keystore_mode", "UNKNOWN"),
    }


@router.post("/api/oauth/initiate")
async def initiate_oauth(payload: OAuthInitiatePayload):
    try:
        res = salesforce_oauth_service.initiate_authorization(
            environment=payload.environment,
            client_id=payload.clientId,
            redirect_uri=payload.redirectUri
        )
        return res
    except Exception as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


@router.post("/api/oauth/callback")
async def handle_oauth_callback(payload: OAuthCallbackPayload):
    try:
        res = await salesforce_oauth_service.exchange_authorization_code(
            transaction_id=payload.transactionId,
            state=payload.state,
            code=payload.code,
            redirect_uri=payload.redirectUri
        )
        return res
    except OAuthKeystoreError as ke:
        return JSONResponse(status_code=503, content={"error": str(ke), "code": "OAUTH_KEYSTORE_ERROR"})
    except Exception as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


@router.post("/api/oauth/refresh")
async def refresh_oauth():
    if getattr(oauth_token_storage, "keystore_error", None):
        return JSONResponse(
            status_code=503,
            content={
                "error": oauth_token_storage.keystore_error,
                "code": "OAUTH_KEYSTORE_ERROR",
            },
        )
    success = await salesforce_oauth_service.refresh_access_token()
    if success:
        return {"status": "REFRESHED", "hasValidAccessToken": True}
    active = oauth_token_storage.get_active_authorization()
    detail = (active.last_oauth_error if active and active.last_oauth_error else None) or "Failed to refresh Salesforce access token"
    return JSONResponse(
        status_code=400,
        content={"error": detail}
    )


@router.post("/api/oauth/disconnect")
async def disconnect_oauth(body: Optional[Dict] = Body(None)):
    from app.execution.dev_testing import dev_testing_manager
    from app.salesforce.record_service import salesforce_record_service
    org_id = body.get("orgId") if body else None
    if org_id:
        oauth_token_storage.remove_org_authorization(org_id)
        salesforce_record_service.clear_cache(org_id=org_id)
    else:
        active = oauth_token_storage.get_active_authorization()
        if active:
            oauth_token_storage.remove_org_authorization(active.org_id)
            salesforce_record_service.clear_cache(org_id=active.org_id)
    dev_testing_manager.reset_for_org_switch()
    return {"status": "DISCONNECTED", "message": "Salesforce disconnected successfully"}


@router.get("/api/oauth/orgs")
async def list_authorized_orgs():
    active_id = oauth_token_storage.active_org_id
    org_list = []
    for oid, auth in oauth_token_storage.authorized_orgs.items():
        is_cur = (oid == active_id)
        org_list.append(auth.to_safe_dict(is_current=is_cur))
    return org_list


@router.post("/api/oauth/switch-org")
async def switch_active_org(payload: SwitchOrgPayload):
    from app.execution.dev_testing import dev_testing_manager
    prev_id = oauth_token_storage.active_org_id
    success = oauth_token_storage.set_active_org_id(payload.orgId)
    if success:
        if prev_id != payload.orgId:
            dev_testing_manager.reset_for_org_switch()
        active = oauth_token_storage.get_active_authorization()
        return {
            "status": "SWITCHED",
            "activeOrg": active.to_safe_dict(is_current=True) if active else {}
        }
    return JSONResponse(
        status_code=404,
        content={"error": f"Org with ID {payload.orgId} not found in authorized registry"}
    )


@router.post("/api/context/detect-org")
async def detect_salesforce_org(payload: DetectOrgPayload):
    return await multi_org_manager.detect_org(
        hostname=payload.hostname,
        origin=payload.origin,
        environment=payload.environment,
        my_domain=payload.myDomain,
        detected_org_id=payload.detectedOrgId
    )


@router.get("/api/context/active-org")
@router.get("/api/context/org")
async def get_active_org_context():
    active = oauth_token_storage.get_active_authorization()
    if active:
        is_sandbox = "SANDBOX" in (active.environment or "").upper()
        return {
            "orgId": active.org_id,
            "orgName": active.org_name or ("Developer Edition OrgA" if active.environment == "DEVELOPER" else "Salesforce Org"),
            "isSandbox": is_sandbox,
            "instanceUrl": active.instance_url,
            "authMode": "MOCK_SYNTHETIC" if active.is_mock else "SALESFORCE_LIVE",
            "environment": active.environment,
            "status": "CONNECTION_EXPIRED" if active.token_status == "EXPIRED" else "CONNECTED",
        }
    return {
        "orgId": None,
        "orgName": None,
        "isSandbox": False,
        "instanceUrl": None,
        "authMode": "NONE",
        "environment": "DISCONNECTED",
        "status": "DISCONNECTED",
    }


@router.get("/api/context/supported-objects")
async def get_supported_objects():
    try:
        from app.salesforce.record_service import salesforce_record_service
        objs = await salesforce_record_service.list_global_objects(include_unsupported=False)
        supported = [o["name"] for o in objs if o.get("duplicateDetectionSupported")]
        return supported if supported else ["Account", "Contact", "Lead"]
    except Exception:
        return ["Account", "Contact", "Lead"]


DEV_MODE_DISABLED_RESPONSE = {
    "error": "DEV_MODE_DISABLED: mock org fixtures require DQM_DEV_MODE=1",
    "code": "DEV_MODE_DISABLED",
}


@router.get("/api/fixtures/mock-orgs")
async def get_mock_org_fixtures():
    from app.core.config import settings

    if not settings.dev_mode:
        return JSONResponse(status_code=404, content=DEV_MODE_DISABLED_RESPONSE)
    return multi_org_manager.get_mock_fixtures()


@router.post("/api/fixtures/mock-orgs/load")
async def load_mock_org_fixtures():
    from app.core.config import settings

    if not settings.dev_mode:
        return JSONResponse(status_code=403, content=DEV_MODE_DISABLED_RESPONSE)
    return multi_org_manager.load_mock_fixtures()


@router.post("/api/fixtures/mock-orgs/unload")
async def unload_mock_org_fixtures():
    return multi_org_manager.unload_mock_fixtures()
