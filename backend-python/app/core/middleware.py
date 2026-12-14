import os
import re
from fastapi import Request, Response
from fastapi.responses import JSONResponse
from app.core.config import settings
from app.core.security import bootstrap_manager, is_allowed_origin, session_manager

PUBLIC_PATHS = {
    "/api/system/health",
    "/api/system/status",
    "/api/security/pair",
    "/api/security/handshake",
}

LOCAL_CONTROL_PATHS = {
    "/api/system/shutdown",
}

_ALLOWED_HOST_RE = re.compile(
    r"^(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?$",
    re.IGNORECASE,
)


def is_allowed_host(host_header: str | None, client_host: str = "") -> bool:
    """Rejects missing or unexpected Host headers to prevent DNS rebinding against loopback."""
    if not host_header or not host_header.strip():
        return client_host == "testclient"
    clean = host_header.strip()
    if _ALLOWED_HOST_RE.fullmatch(clean):
        return True
    if client_host == "testclient" and clean.lower() in ("testserver", "testserver:80"):
        return True
    return False


def _docs_enabled() -> bool:
    return os.environ.get("DQM_ENABLE_DOCS", "").strip().lower() in ("1", "true", "yes")


def add_cors_headers(response: Response, origin: str | None = None) -> None:
    allowed = origin if (origin and is_allowed_origin(origin)) else settings.ALLOWED_ORIGIN
    response.headers["Access-Control-Allow-Origin"] = allowed
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = (
        "Content-Type, Authorization, X-Extension-Session-Token, "
        "X-Extension-Client-Secret, X-Extension-Bootstrap-Assertion, X-Local-Pairing-Key"
    )
    response.headers["Access-Control-Max-Age"] = "3600"


async def loopback_security_middleware(request: Request, call_next):
    # 1. Enforce local loopback address restriction
    client_host = request.client.host if request.client else ""
    if client_host not in ("127.0.0.1", "::1", "testclient"):
        return JSONResponse(
            status_code=403,
            content={"error": "Forbidden: Local loopback connections only"},
        )

    # 1b. Enforce loopback Host header validation (DNS rebinding defense)
    host_header = request.headers.get("host")
    if not is_allowed_host(host_header, client_host):
        return JSONResponse(
            status_code=403,
            content={"error": f"Forbidden: Unauthorized Host header ({host_header})"},
        )

    # 2. Origin check (SEC-06)
    origin = request.headers.get("origin")
    if origin and not is_allowed_origin(origin):
        return JSONResponse(
            status_code=403,
            content={"error": f"Forbidden: Unauthorized request origin ({origin})"},
        )

    # 3. Handle CORS preflight OPTIONS
    if request.method == "OPTIONS":
        resp = Response(status_code=204)
        add_cors_headers(resp, origin)
        return resp

    # 4. Block interactive API documentation unless explicitly enabled via DQM_ENABLE_DOCS=1
    path = request.url.path
    if path in ("/docs", "/redoc", "/openapi.json") and not _docs_enabled():
        resp = JSONResponse(status_code=404, content={"error": "Not Found"})
        add_cors_headers(resp, origin)
        return resp

    # 5. Local control endpoints (/api/system/shutdown): require session token OR local pairing key
    if path in LOCAL_CONTROL_PATHS:
        session_token = request.headers.get("X-Extension-Session-Token")
        local_key = (
            request.headers.get("X-Local-Pairing-Key")
            or request.headers.get("X-Extension-Client-Secret")
        )
        authed = (
            (bool(session_token) and session_manager.validate_token(session_token))
            or (bool(local_key) and bootstrap_manager.validate_client_secret(local_key))
        )
        if not authed:
            resp = JSONResponse(
                status_code=401,
                content={"error": "Unauthorized: Valid session token or local control key required"},
            )
            add_cors_headers(resp, origin)
            return resp
    # 6. Check protected endpoint session token
    elif path.startswith("/api/") and path not in PUBLIC_PATHS:
        session_token = request.headers.get("X-Extension-Session-Token")
        if not session_token or not session_manager.validate_token(session_token):
            resp = JSONResponse(
                status_code=401,
                content={"error": "Unauthorized: Invalid or missing 256-bit session token"},
            )
            add_cors_headers(resp, origin)
            return resp

    # 7. Process request
    response = await call_next(request)
    add_cors_headers(response, origin)
    return response
