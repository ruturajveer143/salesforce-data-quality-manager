"""Standalone Windows uninstaller for DigiCloud Salesforce Data Quality Manager."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
import urllib.request
import winreg
from pathlib import Path

APP_DISPLAY_NAME = "DigiCloud Salesforce Data Quality Manager"
BACKEND_EXE_NAME = "SalesforceDataQualityManager.exe"
NATIVE_HOST_EXE_NAME = "SalesforceDataQualityManager-NativeHost.exe"
NATIVE_HOST_NAME = "com.digicloud.salesforce_dqm"

MB_OK = 0x0
MB_YESNO = 0x4
MB_ICONERROR = 0x10
MB_ICONQUESTION = 0x20
MB_ICONINFORMATION = 0x40
IDYES = 6

CREATE_NO_WINDOW = 0x08000000


def _msgbox(text: str, title: str, flags: int) -> int:
    return ctypes.windll.user32.MessageBoxW(0, text, title, flags)


def _is_silent(argv: list[str]) -> bool:
    return any(
        a.lower() in ("/s", "-s", "/quiet", "/silent", "--silent")
        for a in argv[1:]
    )


def _stop_backend_processes() -> None:
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:8080/api/system/shutdown",
            method="POST",
            data=b"",
        )
        with urllib.request.urlopen(req, timeout=1.5):
            pass
        time.sleep(0.5)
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


def _delete_registry_entries() -> None:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            try:
                winreg.DeleteValue(key, "DigiCloudSalesforceDQM")
            except FileNotFoundError:
                pass
    except Exception:
        pass

    for subkey in (
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall\DigiCloudSalesforceDQM",
        rf"Software\Google\Chrome\NativeMessagingHosts\{NATIVE_HOST_NAME}",
        rf"Software\Microsoft\Edge\NativeMessagingHosts\{NATIVE_HOST_NAME}",
    ):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)
        except Exception:
            pass


def _remove_shortcuts() -> None:
    try:
        appdata = os.environ.get("APPDATA", "")
        desktop_dir = Path(os.environ.get("USERPROFILE", "")) / "Desktop"
        start_menu_prog_dir = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "DigiCloud"
        start_menu_lnk = start_menu_prog_dir / "Salesforce Data Quality Manager.lnk"
        if start_menu_lnk.is_file():
            start_menu_lnk.unlink(missing_ok=True)
        if start_menu_prog_dir.is_dir() and not any(start_menu_prog_dir.iterdir()):
            start_menu_prog_dir.rmdir()
        desktop_lnk = desktop_dir / "Salesforce Data Quality Manager.lnk"
        if desktop_lnk.is_file():
            desktop_lnk.unlink(missing_ok=True)
    except Exception:
        pass


def main() -> int:
    silent = _is_silent(sys.argv)
    if not silent:
        confirm = _msgbox(
            f"Are you sure you want to uninstall {APP_DISPLAY_NAME}?\n\n"
            "Note: Your local compliance audit logs and encrypted credentials in ~/.salesforce-dqm will be preserved for security.",
            f"Uninstall {APP_DISPLAY_NAME}",
            MB_YESNO | MB_ICONQUESTION,
        )
        if confirm != IDYES:
            return 1

    try:
        install_dir = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
        _stop_backend_processes()
        _delete_registry_entries()
        _remove_shortcuts()

        # Schedule detached deletion of install directory after uninstaller exits.
        temp_cwd = os.environ.get("TEMP", str(Path.home()))
        ctypes.windll.shell32.ShellExecuteW(
            None,
            "open",
            "cmd.exe",
            f'/C ping 127.0.0.1 -n 4 >nul & rmdir /s /q "{install_dir}"',
            temp_cwd,
            0,
        )

        if not silent:
            _msgbox(
                f"{APP_DISPLAY_NAME} has been successfully uninstalled.\n\n"
                "Your local audit history and credentials in ~/.salesforce-dqm have been safely preserved.",
                "Uninstall Complete",
                MB_OK | MB_ICONINFORMATION,
            )
        return 0
    except Exception as exc:
        if not silent:
            _msgbox(f"An error occurred during uninstallation:\n{exc}", "Uninstall Error", MB_OK | MB_ICONERROR)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
