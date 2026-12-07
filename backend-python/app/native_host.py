import json
import os
import struct
import sys
from app.core.config import settings
from app.core.security import bootstrap_manager


def _ensure_binary_stdio() -> None:
    if sys.platform == "win32":
        try:
            import msvcrt
            msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
            msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
        except Exception:
            pass


def _read_native_message():
    raw_len = sys.stdin.buffer.read(4)
    if len(raw_len) < 4:
        return None
    msg_len = struct.unpack("<I", raw_len)[0]
    if msg_len == 0 or msg_len > 1048576:
        return None
    raw_msg = sys.stdin.buffer.read(msg_len)
    if len(raw_msg) < msg_len:
        return None
    return json.loads(raw_msg.decode("utf-8"))


def _write_native_message(payload: dict) -> None:
    encoded = json.dumps(payload).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("<I", len(encoded)))
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()


def main() -> int:
    _ensure_binary_stdio()

    expected_caller = f"chrome-extension://{settings.ALLOWED_EXTENSION_ID}/"
    if len(sys.argv) < 2 or sys.argv[1].strip().lower() != expected_caller.lower():
        _write_native_message({"ok": False, "error": "UNAUTHORIZED_CALLER_ORIGIN"})
        return 1

    try:
        req = _read_native_message()
        if req is None:
            return 0

        action = str(req.get("action", "")).upper()

        if action == "PING":
            _write_native_message({
                "ok": True,
                "status": "READY",
                "runtime": "python",
                "extensionId": settings.ALLOWED_EXTENSION_ID,
            })
            return 0

        if action == "BACKEND_STATUS":
            from app.core.lifecycle import get_backend_status
            st = get_backend_status()
            _write_native_message({"ok": st.get("state") != "Error", **st})
            return 0

        if action == "START_BACKEND":
            from app.core.lifecycle import start_backend
            res = start_backend()
            _write_native_message(res)
            return 0

        if action == "STOP_BACKEND":
            from app.core.lifecycle import stop_backend
            res = stop_backend()
            _write_native_message(res)
            return 0

        if action == "RESTART_BACKEND":
            from app.core.lifecycle import restart_backend
            res = restart_backend()
            _write_native_message(res)
            return 0

        if action == "SET_LOGIN_STARTUP":
            from app.core.lifecycle import set_login_startup
            enabled = bool(req.get("enabled", True))
            actual = set_login_startup(enabled)
            _write_native_message({"ok": True, "loginStartup": actual})
            return 0

        assertion = bootstrap_manager.create_bootstrap_assertion(settings.ALLOWED_EXTENSION_ID)
        _write_native_message({"ok": True, **assertion})
        return 0
    except Exception as exc:
        _write_native_message({"ok": False, "error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
