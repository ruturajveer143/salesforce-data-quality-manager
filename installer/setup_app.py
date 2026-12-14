"""Standalone Windows installer for DigiCloud Salesforce Data Quality Manager."""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import winreg
import zipfile
from pathlib import Path

APP_DISPLAY_NAME = "DigiCloud Salesforce Data Quality Manager"
APP_VERSION = "1.0.0"
PUBLISHER = "DigiCloud Solutions"
BACKEND_EXE_NAME = "SalesforceDataQualityManager.exe"
NATIVE_HOST_EXE_NAME = "SalesforceDataQualityManager-NativeHost.exe"
ICON_NAME = "SalesforceDataQualityManager.ico"
UNINSTALL_EXE_NAME = "uninstall.exe"
NATIVE_HOST_NAME = "com.digicloud.salesforce_dqm"
ALLOWED_ORIGIN = "chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk/"

MB_OK = 0x0
MB_OKCANCEL = 0x1
MB_ICONERROR = 0x10
MB_ICONINFORMATION = 0x40
IDOK = 1

CREATE_NO_WINDOW = 0x08000000


def _msgbox(text: str, title: str, flags: int) -> int:
    return ctypes.windll.user32.MessageBoxW(0, text, title, flags)


def _parse_flags(argv: list[str]) -> tuple[bool, bool, bool, str | None]:
    raw_args = argv[1:]
    lower_args = [a.lower() for a in raw_args]
    is_silent = any(
        a in ("/s", "-s", "/quiet", "/silent", "--silent") for a in lower_args
    )
    no_startup = "/nostartup" in lower_args
    no_run = "/norun" in lower_args
    custom_dir = None
    for idx, arg in enumerate(raw_args):
        if arg.lower().startswith("/d="):
            tail = " ".join(raw_args[idx:])[3:].strip().strip('"')
            if tail:
                custom_dir = tail
            break
    return is_silent, no_startup, no_run, custom_dir


def _read_local_control_key() -> str:
    candidates: list[Path] = []
    if os.environ.get("DQM_DIR"):
        candidates.append(Path(os.environ["DQM_DIR"]))
    candidates.append(Path.home() / ".salesforce-dqm")
    user_prof = os.environ.get("USERPROFILE")
    if user_prof:
        candidates.append(Path(user_prof) / ".salesforce-dqm")
    for dqm_dir in candidates:
        try:
            ks = dqm_dir / "pairing-keystore.properties"
            if ks.is_file():
                for line in ks.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line.startswith("pairedClientSecret="):
                        val = line.split("=", 1)[1].strip()
                        if val:
                            return val
        except Exception:
            continue
    return ""


def _stop_running_backend() -> None:
    try:
        headers: dict[str, str] = {}
        local_key = _read_local_control_key()
        if local_key:
            headers["X-Local-Pairing-Key"] = local_key
        req = urllib.request.Request(
            "http://127.0.0.1:8080/api/system/shutdown",
            method="POST",
            data=b"",
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=1.5):
            pass
        time.sleep(0.6)
    except urllib.error.HTTPError as http_err:
        if http_err.code in (401, 403):
            sys.stderr.write(
                f"[WARN] Graceful shutdown rejected (HTTP {http_err.code}): missing or mismatched "
                "local pairing key (e.g. elevated user profile mismatch). Falling back to taskkill.\n"
            )
    except Exception:
        pass

    for exe_name in (BACKEND_EXE_NAME, NATIVE_HOST_EXE_NAME):
        try:
            subprocess.run(
                ["taskkill", "/F", "/IM", exe_name, "/T"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
                timeout=5,
            )
        except Exception:
            pass
    time.sleep(0.5)


def _backup_legacy_java_if_present(target_dir: Path) -> None:
    try:
        legacy_runtime = target_dir / "runtime"
        legacy_app = target_dir / "app"
        legacy_exe = target_dir / BACKEND_EXE_NAME
        if legacy_runtime.is_dir() and legacy_app.is_dir():
            rollback_dir = target_dir / "_java_rollback"
            rollback_dir.mkdir(parents=True, exist_ok=True)
            rb_runtime = rollback_dir / "runtime"
            rb_app = rollback_dir / "app"
            rb_exe = rollback_dir / BACKEND_EXE_NAME
            if not rb_runtime.exists():
                shutil.move(str(legacy_runtime), str(rb_runtime))
            if not rb_app.exists():
                shutil.move(str(legacy_app), str(rb_app))
            if legacy_exe.is_file() and not rb_exe.exists():
                shutil.copy2(str(legacy_exe), str(rb_exe))
    except Exception:
        pass


def _resolve_payload_zip() -> Path:
    base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    payload = base_dir / "payload.zip"
    if not payload.is_file():
        raise FileNotFoundError(
            "Installer payload resource 'payload.zip' not found inside setup executable."
        )
    return payload


def _extract_payload(target_dir: Path) -> None:
    payload_zip = _resolve_payload_zip()
    resolved_target = target_dir.resolve()
    with zipfile.ZipFile(payload_zip, "r") as zf:
        for member in zf.infolist():
            dest_path = (resolved_target / member.filename).resolve()
            if not (dest_path == resolved_target or resolved_target in dest_path.parents):
                raise RuntimeError("Zip traversal security restriction triggered.")
            if member.is_dir():
                dest_path.mkdir(parents=True, exist_ok=True)
            else:
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src, open(dest_path, "wb") as dst:
                    shutil.copyfileobj(src, dst)


def _create_shortcuts(target_dir: Path, app_exe: Path, app_ico: Path) -> None:
    try:
        appdata = os.environ.get("APPDATA", "")
        desktop_dir = Path(os.environ.get("USERPROFILE", "")) / "Desktop"
        start_menu_prog_dir = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "DigiCloud"
        start_menu_prog_dir.mkdir(parents=True, exist_ok=True)

        links = [
            start_menu_prog_dir / "Salesforce Data Quality Manager.lnk",
            desktop_dir / "Salesforce Data Quality Manager.lnk",
        ]
        icon_line = f's.IconLocation = "{app_ico}"' if app_ico.is_file() else ""
        vbs_lines = ['Set sh = CreateObject("WScript.Shell")']
        for lnk_path in links:
            if not lnk_path.parent.is_dir():
                continue
            vbs_lines.extend([
                f'Set s = sh.CreateShortcut("{lnk_path}")',
                f's.TargetPath = "{app_exe}"',
                's.Arguments = "--tray"',
                f's.WorkingDirectory = "{target_dir}"',
                icon_line,
                f's.Description = "{APP_DISPLAY_NAME}"',
                "s.Save",
            ])
        vbs_script = "\r\n".join(line for line in vbs_lines if line)
        with tempfile.NamedTemporaryFile("w", suffix=".vbs", delete=False, encoding="utf-8") as tmp:
            tmp.write(vbs_script)
            tmp_path = tmp.name
        try:
            subprocess.run(
                ["wscript.exe", "//B", "//Nologo", tmp_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
                timeout=10,
            )
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    except Exception:
        pass


def _register_native_messaging_host(target_dir: Path) -> None:
    try:
        native_host_exe = target_dir / NATIVE_HOST_EXE_NAME
        manifest_path = target_dir / f"{NATIVE_HOST_NAME}.json"
        manifest_obj = {
            "name": NATIVE_HOST_NAME,
            "description": "DigiCloud Salesforce Data Quality Manager Automatic Local Session Bootstrap Host",
            "path": str(native_host_exe),
            "type": "stdio",
            "allowed_origins": [ALLOWED_ORIGIN],
        }
        manifest_path.write_text(json.dumps(manifest_obj, indent=2) + "\n", encoding="utf-8")
        for subkey in (
            rf"Software\Google\Chrome\NativeMessagingHosts\{NATIVE_HOST_NAME}",
            rf"Software\Microsoft\Edge\NativeMessagingHosts\{NATIVE_HOST_NAME}",
        ):
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, subkey) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest_path))
    except Exception:
        pass


def _register_startup_and_uninstall(
    target_dir: Path, app_exe: Path, app_ico: Path, uninstaller_exe: Path, no_startup: bool
) -> None:
    if not no_startup:
        try:
            with winreg.CreateKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
            ) as key:
                winreg.SetValueEx(key, "DigiCloudSalesforceDQM", 0, winreg.REG_SZ, f'"{app_exe}" --tray')
        except Exception:
            pass

    try:
        with winreg.CreateKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Uninstall\DigiCloudSalesforceDQM",
        ) as key:
            display_icon = str(app_ico) if app_ico.is_file() else str(app_exe)
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_DISPLAY_NAME)
            winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
            winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, PUBLISHER)
            winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(target_dir))
            winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, display_icon)
            winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, f'"{uninstaller_exe}"')
            winreg.SetValueEx(key, "QuietUninstallString", 0, winreg.REG_SZ, f'"{uninstaller_exe}" /S')
            winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, 135000)
    except Exception:
        pass


def main() -> int:
    is_silent, no_startup, no_run, custom_dir = _parse_flags(sys.argv)
    local_appdata = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
    target_dir = Path(custom_dir) if custom_dir else Path(local_appdata) / "DigiCloud" / "SalesforceDataQualityManager"

    if not is_silent:
        choice = _msgbox(
            f"Welcome to {APP_DISPLAY_NAME} Setup.\n\n"
            f"This installer will install the standalone Python application (no Java, .NET, or external Python prerequisites) to:\n"
            f"{target_dir}\n\nClick OK to proceed with installation.",
            f"{APP_DISPLAY_NAME} Setup",
            MB_OKCANCEL | MB_ICONINFORMATION,
        )
        if choice != IDOK:
            return 1

    try:
        _stop_running_backend()
        if not target_dir.exists():
            target_dir.mkdir(parents=True, exist_ok=True)
        else:
            _backup_legacy_java_if_present(target_dir)

        _extract_payload(target_dir)

        app_exe = target_dir / BACKEND_EXE_NAME
        app_ico = target_dir / ICON_NAME
        uninstaller_exe = target_dir / UNINSTALL_EXE_NAME

        _create_shortcuts(target_dir, app_exe, app_ico)
        _register_startup_and_uninstall(target_dir, app_exe, app_ico, uninstaller_exe, no_startup)
        _register_native_messaging_host(target_dir)

        if not no_run and app_exe.is_file():
            ctypes.windll.shell32.ShellExecuteW(
                None, "open", str(app_exe), None, str(target_dir), 0
            )

        if not is_silent:
            _msgbox(
                f"{APP_DISPLAY_NAME} has been successfully installed!\n\n"
                "The Python backend is running quietly in the background on 127.0.0.1:8080.\n"
                "You can now open Chrome and launch the Salesforce Data Quality Manager extension.",
                "Installation Complete",
                MB_OK | MB_ICONINFORMATION,
            )
        return 0
    except Exception as exc:
        if not is_silent:
            _msgbox(f"Installation failed:\n{exc}", "Installation Error", MB_OK | MB_ICONERROR)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
