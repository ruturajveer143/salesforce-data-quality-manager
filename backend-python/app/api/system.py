import os
import signal
import time
import asyncio
from fastapi import APIRouter, Body
from typing import Dict, Optional
from app.core.config import settings
from app.core.lifecycle import get_backend_status, set_login_startup
from app.core.security import bootstrap_manager, session_manager

router = APIRouter(prefix="/api/system", tags=["System"])

SERVER_START_TIME = time.time()


@router.get("/health")
@router.get("/status")
async def get_system_health():
    active_org_id = None
    environment = "DISCONNECTED"
    try:
        from app.salesforce.token_storage import oauth_token_storage
        active_auth = oauth_token_storage.get_active_authorization()
        if active_auth and active_auth.org_id:
            active_org_id = active_auth.org_id
            environment = active_auth.environment or "PRODUCTION"
    except Exception:
        pass

    uptime_seconds = int(time.time() - SERVER_START_TIME)

    return {
        "status": "HEALTHY",
        "service": "salesforce-data-quality-manager",
        "version": "1.0.0",
        "port": settings.PORT,
        "uptimeSeconds": uptime_seconds,
        "paired": bootstrap_manager.is_paired(),
        "authMode": "NATIVE_MESSAGING_AUTO",
        "nativeMessagingHost": settings.NATIVE_HOST_NAME,
        "allowedExtensionId": settings.ALLOWED_EXTENSION_ID,
        "sessionTtlSeconds": session_manager.default_ttl_seconds,
        "activeOrgId": active_org_id,
        "environment": environment
    }


@router.post("/shutdown")
async def shutdown_system():
    try:
        from app.database.audit_store import persistent_audit_store
        persistent_audit_store.export_legacy_json_snapshot()
    except Exception:
        pass

    async def schedule_exit():
        await asyncio.sleep(0.5)
        os.kill(os.getpid(), signal.SIGTERM)

    asyncio.create_task(schedule_exit())
    return {
        "status": "SHUTDOWN_REQUESTED",
        "message": "Salesforce Data Quality Manager backend shutdown initiated"
    }


@router.get("/lifecycle")
async def get_system_lifecycle():
    return get_backend_status()


@router.post("/login-startup")
async def update_login_startup(payload: Optional[Dict] = Body(None)):
    enabled = bool((payload or {}).get("enabled", True))
    actual = set_login_startup(enabled)
    return {"ok": True, "loginStartup": actual}
