from fastapi import Request, Response
from fastapi.responses import JSONResponse
from app.core.config import settings
from app.core.security import is_allowed_origin, session_manager

PUBLIC_PATHS = {
    "/api/system/health",
    "/api/system/status",
    "/api/system/shutdown",
    "/api/security/pair",
    "/api/security/handshake",
    "/docs",
    "/openapi.json",
    "/redoc",
}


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

    # 4. Check protected endpoint session token
    path = request.url.path
    if path.startswith("/api/") and path not in PUBLIC_PATHS:
        session_token = request.headers.get("X-Extension-Session-Token")
        if not session_token or not session_manager.validate_token(session_token):
            resp = JSONResponse(
                status_code=401,
                content={"error": "Unauthorized: Invalid or missing 256-bit session token"},
            )
            add_cors_headers(resp, origin)
            return resp

    # 5. Process request
    response = await call_next(request)
    add_cors_headers(response, origin)
    return response
