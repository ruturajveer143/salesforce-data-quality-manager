import json
from typing import Any, Dict, Optional
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from app.core.config import settings
from app.core.security import bootstrap_manager, is_strict_extension_origin, session_manager

router = APIRouter(prefix="/api/security", tags=["Security"])


@router.post("/pair")
async def pair_extension_removed():
    return JSONResponse(
        status_code=410,
        content={
            "error": "Manual OTP pairing has been removed. The Chrome Extension connects automatically using Chrome Native Messaging.",
            "status": "OTP_PAIRING_REMOVED",
        },
    )


@router.api_route("/handshake", methods=["GET", "POST"])
async def handshake(
    request: Request,
    x_extension_client_secret: Optional[str] = Header(None, alias="X-Extension-Client-Secret"),
    x_local_pairing_key: Optional[str] = Header(None, alias="X-Local-Pairing-Key"),
    x_extension_bootstrap_assertion: Optional[str] = Header(None, alias="X-Extension-Bootstrap-Assertion"),
):
    origin = request.headers.get("origin")
    if not is_strict_extension_origin(origin):
        return JSONResponse(
            status_code=403,
            content={
                "error": f"Forbidden: Exact Chrome Extension Origin ({settings.ALLOWED_ORIGIN}) is required.",
                "status": "UNAUTHORIZED_ORIGIN",
            },
        )

    # 1. Primary Zero-Manual-Pairing path: Chrome Native Messaging single-use HMAC assertion
    assertion_obj: Optional[Dict[str, Any]] = None
    if x_extension_bootstrap_assertion:
        try:
            assertion_obj = json.loads(x_extension_bootstrap_assertion)
        except Exception:
            assertion_obj = None

    if assertion_obj is None:
        try:
            raw_body = await request.body()
            if raw_body and raw_body.strip():
                body_json = json.loads(raw_body.decode("utf-8"))
                if isinstance(body_json, dict):
                    assertion_obj = body_json.get("bootstrapAssertion") or (
                        body_json if "signature" in body_json and "nonce" in body_json else None
                    )
        except Exception:
            assertion_obj = None

    if assertion_obj is not None:
        ok, reason = bootstrap_manager.verify_bootstrap_assertion(assertion_obj)
        if not ok:
            return JSONResponse(
                status_code=403,
                content={
                    "error": f"Forbidden: Bootstrap assertion rejected ({reason}).",
                    "status": "BOOTSTRAP_REJECTED",
                    "reason": reason,
                },
            )
        issued = session_manager.issue_session()
        return {
            **issued,
            "status": "CONNECTED",
            "authMode": "NATIVE_MESSAGING_BOOTSTRAP",
        }

    # 2. Local trusted keystore credential fallback (for local diagnostic scripts, never embedded in Extension JS)
    client_secret = x_extension_client_secret or x_local_pairing_key
    if bootstrap_manager.validate_client_secret(client_secret):
        issued = session_manager.issue_session()
        return {
            **issued,
            "status": "CONNECTED",
            "authMode": "LOCAL_KEYSTORE",
        }

    return JSONResponse(
        status_code=403,
        content={
            "error": "Forbidden: Missing valid Native Messaging bootstrap proof or local credential.",
            "status": "UNAUTHORIZED_EXTENSION",
        },
    )


@router.post("/rotate")
async def rotate_session_token(request: Request):
    origin = request.headers.get("origin")
    if not is_strict_extension_origin(origin):
        return JSONResponse(
            status_code=403,
            content={
                "error": f"Forbidden: Exact Chrome Extension Origin ({settings.ALLOWED_ORIGIN}) is required.",
                "status": "UNAUTHORIZED_ORIGIN",
            },
        )
    new_token = session_manager.rotate_token(grace_period_seconds=60)
    return {
        "sessionToken": new_token,
        "expiresInSeconds": session_manager.default_ttl_seconds,
        "expiresAt": int(session_manager.token_expires_at),
        "tokenType": "256-bit-hex",
        "status": "ROTATED",
        "gracePeriodSeconds": 60,
    }
