"""Windows backend process lifecycle, single-instance locking, and startup management."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from app.core.config import settings

PROCESS_STATE_FILE = "backend-process.json"
TRAY_STATE_FILE = "tray-process.json"
RUN_REG_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_REG_VALUE_NAME = "DigiCloudSalesforceDQM"
BACKEND_MUTEX_NAME = "Local\\DigiCloud_Salesforce_DQM_Backend_Mutex"
TRAY_MUTEX_NAME = "Local\\DigiCloud_Salesforce_DQM_Tray_Mutex"

_CREATE_NO_WINDOW = 0x08000000
_CREATE_NEW_PROCESS_GROUP = 0x00000200


def _process_file() -> Path:
    return settings.dqm_dir / PROCESS_STATE_FILE


def _tray_file() -> Path:
    return settings.dqm_dir / TRAY_STATE_FILE


def acquire_named_mutex(name: str):
    """Acquires a Windows named mutex and returns handle, or None if already held by another instance."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            return None
        last_err = kernel32.GetLastError()
        ERROR_ALREADY_EXISTS = 183
        if last_err == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return None
        return handle
    except Exception:
        return True


def release_named_mutex(handle) -> None:
    if sys.platform != "win32" or not handle or handle is True:
        return
    try:
        import ctypes
        ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        pass


def _query_windows_process_image(pid: int) -> Optional[str]:
    if sys.platform != "win32" or not pid or pid <= 0:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return None
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)) or exit_code.value != STILL_ACTIVE:
                return None
            buf_size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(1024)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_size)):
                return buf.value
            return ""
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return None


def _is_dqm_image_path(image_path: Optional[str]) -> bool:
    if image_path is None:
        return False
    low = image_path.lower()
    if not low:
        return False
    return "salesforcedataqualitymanager" in low or "python" in low


def _is_dqm_pid_alive(pid: Optional[int]) -> bool:
    if not pid:
        return False
    if sys.platform != "win32":
        try:
            os.kill(int(pid), 0)
            return True
        except Exception:
            return False
    img = _query_windows_process_image(int(pid))
    return _is_dqm_image_path(img)


def _terminate_verified_dqm_pid(pid: Optional[int]) -> bool:
    if sys.platform != "win32" or not _is_dqm_pid_alive(pid):
        return False
    try:
        import ctypes
        PROCESS_TERMINATE = 0x0001
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            if not _is_dqm_pid_alive(pid):
                return False
            return bool(kernel32.TerminateProcess(handle, 0))
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def read_tracked_process() -> Optional[Dict[str, Any]]:
    pf = _process_file()
    try:
        if pf.is_file():
            data = json.loads(pf.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("pid"):
                return data
    except Exception:
        pass
    return None


def register_current_backend_process(port: int = settings.PORT) -> None:
    try:
        payload = {
            "pid": os.getpid(),
            "exe": str(Path(sys.executable).resolve()),
            "port": int(port),
            "startedAt": time.time(),
            "managed": True,
        }
        pf = _process_file()
        pf.parent.mkdir(parents=True, exist_ok=True)
        pf.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception:
        pass


def unregister_current_backend_process() -> None:
    try:
        tracked = read_tracked_process()
        if tracked and int(tracked.get("pid", 0)) == os.getpid():
            _process_file().unlink(missing_ok=True)
    except Exception:
        pass


def register_tray_process() -> None:
    try:
        payload = {"pid": os.getpid(), "exe": str(Path(sys.executable).resolve()), "startedAt": time.time()}
        tf = _tray_file()
        tf.parent.mkdir(parents=True, exist_ok=True)
        tf.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception:
        pass


def unregister_tray_process() -> None:
    try:
        tf = _tray_file()
        if tf.is_file():
            data = json.loads(tf.read_text(encoding="utf-8"))
            if int(data.get("pid", 0)) == os.getpid():
                tf.unlink(missing_ok=True)
    except Exception:
        pass


def is_tray_running() -> bool:
    try:
        tf = _tray_file()
        if tf.is_file():
            data = json.loads(tf.read_text(encoding="utf-8"))
            return _is_dqm_pid_alive(data.get("pid"))
    except Exception:
        pass
    return False


def probe_backend_port(host: str = settings.HOST, port: int = settings.PORT) -> Tuple[str, Optional[Dict[str, Any]]]:
    """
    Checks port 8080 ownership safely.
    Returns ('DQM_HEALTHY', health_json), ('PORT_OCCUPIED_OTHER', None), or ('FREE', None).
    """
    try:
        req = urllib.request.Request(f"http://{host}:{port}/api/system/health", method="GET")
        with urllib.request.urlopen(req, timeout=1.2) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                if isinstance(data, dict) and data.get("service") == "salesforce-data-quality-manager":
                    return "DQM_HEALTHY", data
                return "PORT_OCCUPIED_OTHER", None
            return "PORT_OCCUPIED_OTHER", None
    except urllib.error.HTTPError:
        return "PORT_OCCUPIED_OTHER", None
    except Exception:
        pass

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.5)
            if sock.connect_ex((host, int(port))) == 0:
                return "PORT_OCCUPIED_OTHER", None
    except Exception:
        pass
    return "FREE", None


def _frozen_app_exe() -> Optional[Path]:
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable).resolve()
    sibling = exe.parent / "SalesforceDataQualityManager.exe"
    if sibling.is_file():
        return sibling
    if "nativehost" not in exe.name.lower() and "uninstall" not in exe.name.lower() and "setup" not in exe.name.lower():
        return exe
    return None


def resolve_backend_executable() -> Tuple[list, Path]:
    frozen_app = _frozen_app_exe()
    if frozen_app is not None:
        return [str(frozen_app), "--server-only"], frozen_app.parent
    backend_root = Path(__file__).resolve().parents[2]
    appdata_exe = Path.home() / "AppData" / "Local" / "DigiCloud" / "SalesforceDataQualityManager" / "SalesforceDataQualityManager.exe"
    if appdata_exe.is_file() and os.environ.get("DQM_USE_SOURCE_BACKEND") != "1":
        return [str(appdata_exe), "--server-only"], appdata_exe.parent
    return [sys.executable, "-m", "app.main", "--server-only"], backend_root


def resolve_tray_executable() -> Tuple[list, Path]:
    frozen_app = _frozen_app_exe()
    if frozen_app is not None:
        return [str(frozen_app), "--tray"], frozen_app.parent
    backend_root = Path(__file__).resolve().parents[2]
    appdata_exe = Path.home() / "AppData" / "Local" / "DigiCloud" / "SalesforceDataQualityManager" / "SalesforceDataQualityManager.exe"
    if appdata_exe.is_file() and os.environ.get("DQM_USE_SOURCE_BACKEND") != "1":
        return [str(appdata_exe), "--tray"], appdata_exe.parent
    return [sys.executable, "-m", "app.main", "--tray"], backend_root


def get_login_startup() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_SUBKEY, 0, winreg.KEY_READ) as k:
            val, _ = winreg.QueryValueEx(k, RUN_REG_VALUE_NAME)
            return bool(str(val or "").strip())
    except FileNotFoundError:
        return False
    except Exception:
        return False


def set_login_startup(enabled: bool) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_REG_SUBKEY) as k:
            if enabled:
                cmd, _ = resolve_tray_executable()
                exe_path = cmd[0]
                reg_val = f'"{exe_path}" --tray' if "salesforcedataqualitymanager" in exe_path.lower() else f'"{exe_path}" -m app.main --tray'
                winreg.SetValueEx(k, RUN_REG_VALUE_NAME, 0, winreg.REG_SZ, reg_val)
            else:
                try:
                    winreg.DeleteValue(k, RUN_REG_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return get_login_startup()
    except Exception:
        return get_login_startup()


def get_backend_status(override_state: Optional[str] = None) -> Dict[str, Any]:
    tracked = read_tracked_process()
    tracked_pid = tracked.get("pid") if tracked else None
    pid_alive = _is_dqm_pid_alive(tracked_pid)
    if tracked and not pid_alive:
        try:
            _process_file().unlink(missing_ok=True)
        except Exception:
            pass
        tracked_pid = None

    port_state, health = probe_backend_port()
    error_msg = None
    if port_state == "DQM_HEALTHY":
        state = override_state or "Running"
    elif port_state == "PORT_OCCUPIED_OTHER":
        state = "Error"
        error_msg = f"Port {settings.PORT} is occupied by an unrelated application (refusing to terminate external process)."
    elif override_state in ("Starting", "Stopping"):
        state = override_state
    elif pid_alive:
        state = "Starting"
    else:
        state = "Stopped"

    return {
        "state": state,
        "managedPid": tracked_pid,
        "port": settings.PORT,
        "health": health,
        "error": error_msg,
        "loginStartup": get_login_startup(),
        "trayRunning": is_tray_running(),
    }


def _clean_spawn_env(cwd: Path, use_frozen: bool) -> Dict[str, str]:
    """Builds a clean environment when launching a frozen PyInstaller child so _MEIPASS2 does not leak."""
    env = dict(os.environ)
    for pyi_var in ("_MEIPASS", "_MEIPASS2", "_PYI_ARCHIVE_FILE", "_PYI_SPLASH_IPC", "PYTHONHOME", "TCL_LIBRARY", "TK_LIBRARY"):
        env.pop(pyi_var, None)
    if use_frozen:
        env.pop("PYTHONPATH", None)
    else:
        env.setdefault("PYTHONPATH", str(cwd))
    return env


def start_backend(timeout_seconds: float = 35.0) -> Dict[str, Any]:
    current = get_backend_status()
    if current["state"] == "Running":
        return {"ok": True, **current, "message": "Backend is already running"}
    if current["state"] == "Error":
        return {"ok": False, **current}

    cmd, cwd = resolve_backend_executable()
    try:
        is_frozen_target = str(cmd[0]).lower().endswith(".exe") and "python" not in Path(cmd[0]).name.lower()
        env = _clean_spawn_env(Path(__file__).resolve().parents[2], is_frozen_target)
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=(_CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP) if sys.platform == "win32" else 0,
            close_fds=True,
        )
        try:
            pf = _process_file()
            pf.parent.mkdir(parents=True, exist_ok=True)
            pf.write_text(
                json.dumps({"pid": proc.pid, "exe": cmd[0], "port": settings.PORT, "startedAt": time.time(), "managed": True}, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass
    except Exception as exc:
        return {"ok": False, "state": "Error", "error": str(exc), "port": settings.PORT}

    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        st = get_backend_status()
        if st["state"] in ("Running", "Error"):
            return {"ok": st["state"] == "Running", **st}
        time.sleep(0.35)

    final_st = get_backend_status()
    return {
        "ok": final_st["state"] == "Running",
        **final_st,
        "error": final_st.get("error") or "Backend startup timed out",
    }


def _read_local_control_key() -> str:
    """Reads pairedClientSecret from the local pairing keystore for authenticated shutdown."""
    try:
        ks_path = settings.pairing_keystore_path
        if ks_path.is_file():
            for line in ks_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("pairedClientSecret="):
                    return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return ""


def stop_backend(timeout_seconds: float = 10.0) -> Dict[str, Any]:
    current = get_backend_status()
    if current["state"] == "Error":
        return {"ok": False, **current}

    tracked = read_tracked_process()
    tracked_pid = tracked.get("pid") if tracked else None

    if current["state"] == "Stopped" and not _is_dqm_pid_alive(tracked_pid):
        return {"ok": True, **current, "message": "Backend is already stopped"}

    shutdown_warning: Optional[str] = None
    if probe_backend_port()[0] == "DQM_HEALTHY":
        try:
            headers = {}
            local_key = _read_local_control_key()
            if local_key:
                headers["X-Local-Pairing-Key"] = local_key
            req = urllib.request.Request(
                f"http://{settings.HOST}:{settings.PORT}/api/system/shutdown",
                data=b"",
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=2.5) as _:
                pass
        except urllib.error.HTTPError as http_err:
            if http_err.code in (401, 403):
                shutdown_warning = (
                    f"Graceful shutdown rejected with HTTP {http_err.code}: "
                    "missing or mismatched local pairing key; falling back to verified PID termination."
                )
        except Exception:
            pass

    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        port_state, _ = probe_backend_port()
        if port_state != "DQM_HEALTHY" and not _is_dqm_pid_alive(tracked_pid):
            break
        time.sleep(0.25)

    # Terminate ONLY our verified tracked DQM process if graceful shutdown did not finish in time
    if _is_dqm_pid_alive(tracked_pid):
        _terminate_verified_dqm_pid(tracked_pid)
        time.sleep(0.4)

    try:
        _process_file().unlink(missing_ok=True)
    except Exception:
        pass

    final_st = get_backend_status()
    result = {"ok": final_st["state"] == "Stopped", **final_st}
    if shutdown_warning:
        result["warning"] = shutdown_warning
    return result


def restart_backend() -> Dict[str, Any]:
    stop_res = stop_backend()
    if stop_res.get("state") == "Error":
        return stop_res
    time.sleep(0.4)
    return start_backend()
