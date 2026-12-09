import os
import sys

# Windows GUI / PyInstaller console=False protection
if sys.stdout is None or sys.stderr is None:
    log_dir = os.path.expanduser("~/.salesforce-dqm")
    os.makedirs(log_dir, exist_ok=True)
    log_file = open(os.path.join(log_dir, "backend-service.log"), "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log_file
    if sys.stderr is None:
        sys.stderr = log_file

if sys.platform == "win32":
    import asyncio
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.core.config import settings
from app.core.middleware import loopback_security_middleware
from app.core.native_messaging import ensure_native_messaging_registered
from app.api import system, security, oauth, records, duplicates, proposals, dev_testing, recovery, audit, bulk_merge


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    try:
        ensure_native_messaging_registered()
    except Exception:
        pass
    yield


_enable_docs = os.environ.get("DQM_ENABLE_DOCS", "").strip().lower() in ("1", "true", "yes")

app = FastAPI(
    title="DigiCloud Salesforce Data Quality Manager",
    version="1.0.0",
    docs_url="/docs" if _enable_docs else None,
    redoc_url="/redoc" if _enable_docs else None,
    openapi_url="/openapi.json" if _enable_docs else None,
    lifespan=lifespan,
)

# Enforce loopback address, origin checking, CORS, and session token verification
app.middleware("http")(loopback_security_middleware)

# Include core system routers
app.include_router(system.router)
app.include_router(security.router)
app.include_router(oauth.router)
app.include_router(records.router)
app.include_router(duplicates.router)
app.include_router(proposals.router)
app.include_router(dev_testing.router)
app.include_router(recovery.router)
app.include_router(audit.router)
app.include_router(bulk_merge.router)


def main():
    import multiprocessing
    multiprocessing.freeze_support()

    args = [a.lower() for a in sys.argv[1:]]
    if "--tray" in args:
        from app.tray import run_system_tray
        raise SystemExit(run_system_tray())

    from app.core.lifecycle import (
        BACKEND_MUTEX_NAME,
        acquire_named_mutex,
        probe_backend_port,
        register_current_backend_process,
        release_named_mutex,
        unregister_current_backend_process,
    )

    backend_mutex = acquire_named_mutex(BACKEND_MUTEX_NAME)
    if not backend_mutex:
        port_state, _ = probe_backend_port()
        if port_state == "DQM_HEALTHY":
            return
        # Another startup attempt is in flight or stale
        return

    port_state, _ = probe_backend_port()
    if port_state == "PORT_OCCUPIED_OTHER":
        release_named_mutex(backend_mutex)
        print(f"ERROR: Port {settings.PORT} is occupied by an unrelated application.")
        raise SystemExit(2)

    register_current_backend_process(settings.PORT)
    import uvicorn
    try:
        uvicorn.run(
            app,
            host=settings.HOST,
            port=settings.PORT,
            log_level="info",
            reload=False
        )
    finally:
        unregister_current_backend_process()
        release_named_mutex(backend_mutex)


if __name__ == "__main__":
    main()
