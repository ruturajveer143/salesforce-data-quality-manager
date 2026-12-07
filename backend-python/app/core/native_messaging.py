import json
import sys
from pathlib import Path
from typing import Optional
from app.core.config import settings


def resolve_native_host_binary() -> Path:
    """
    Prefer the compiled NativeHost executable next to the running backend executable
    or in workspace dist/SalesforceDataQualityManager; otherwise generate a thin Python
    launcher batch script inside dqm_dir for source-mode development.
    """
    candidates = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "SalesforceDataQualityManager-NativeHost.exe")
    else:
        backend_root = Path(__file__).resolve().parents[2]
        project_root = backend_root.parent
        candidates.append(project_root / "dist" / "SalesforceDataQualityManager" / "SalesforceDataQualityManager-NativeHost.exe")

    appdata_exe = Path.home() / "AppData" / "Local" / "DigiCloud" / "SalesforceDataQualityManager" / "SalesforceDataQualityManager-NativeHost.exe"
    candidates.append(appdata_exe)

    for c in candidates:
        try:
            if c.is_file():
                return c.resolve()
        except Exception:
            pass

    # Fallback dev-mode wrapper script pointing to `python -m app.native_host`
    backend_root = Path(__file__).resolve().parents[2]
    cmd_path = settings.dqm_dir / "SalesforceDataQualityManager-NativeHost.cmd"
    cmd_lines = [
        "@echo off",
        f'set "PYTHONPATH={backend_root}"',
        f'"{sys.executable}" -m app.native_host %*',
    ]
    cmd_path.write_text("\r\n".join(cmd_lines) + "\r\n", encoding="utf-8")
    return cmd_path.resolve()


def ensure_native_messaging_registered(manifest_dir: Optional[Path] = None) -> Optional[Path]:
    """
    Writes the Chrome/Edge Native Messaging host manifest JSON and registers HKCU registry entries
    pointing to our exact Chrome Extension ID without requiring user intervention.
    """
    if sys.platform != "win32":
        return None

    host_bin = resolve_native_host_binary()
    target_dir = manifest_dir or (host_bin.parent if host_bin.name.lower().endswith(".exe") else settings.dqm_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = (target_dir / f"{settings.NATIVE_HOST_NAME}.json").resolve()

    manifest = {
        "name": settings.NATIVE_HOST_NAME,
        "description": "DigiCloud Salesforce Data Quality Manager Automatic Local Session Bootstrap Host",
        "path": str(host_bin),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{settings.ALLOWED_EXTENSION_ID}/"],
    }

    try:
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    except Exception:
        manifest_path = (settings.dqm_dir / f"{settings.NATIVE_HOST_NAME}.json").resolve()
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    try:
        import winreg

        for reg_root in (
            rf"Software\Google\Chrome\NativeMessagingHosts\{settings.NATIVE_HOST_NAME}",
            rf"Software\Microsoft\Edge\NativeMessagingHosts\{settings.NATIVE_HOST_NAME}",
        ):
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, reg_root) as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, str(manifest_path))
    except Exception:
        pass

    return manifest_path
