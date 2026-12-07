"""Pure-Python Windows System Tray controller for DQM backend lifecycle management."""

from __future__ import annotations

import os
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Optional
from app.core.config import settings
from app.core.lifecycle import (
    TRAY_MUTEX_NAME,
    acquire_named_mutex,
    get_backend_status,
    get_login_startup,
    register_tray_process,
    release_named_mutex,
    restart_backend,
    set_login_startup,
    start_backend,
    stop_backend,
    unregister_tray_process,
)

IDM_OPEN_DQM = 1001
IDM_BACKEND_STATUS = 1002
IDM_START_BACKEND = 1003
IDM_STOP_BACKEND = 1004
IDM_RESTART_BACKEND = 1005
IDM_TOGGLE_STARTUP = 1006
IDM_EXIT_DQM = 1007


def _open_dqm_browser() -> None:
    ext_url = f"chrome-extension://{settings.ALLOWED_EXTENSION_ID}/sidepanel/sidepanel.html"
    try:
        for exe_candidate in (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ):
            if Path(exe_candidate).is_file():
                import subprocess
                subprocess.Popen([exe_candidate, ext_url], close_fds=True)
                return
    except Exception:
        pass
    try:
        webbrowser.open(ext_url)
    except Exception:
        pass


def _find_icon_path() -> Optional[Path]:
    search_roots = []
    if getattr(sys, "frozen", False):
        search_roots.append(Path(sys.executable).resolve().parent)
    if hasattr(sys, "_MEIPASS"):
        search_roots.append(Path(sys._MEIPASS))
    backend_root = Path(__file__).resolve().parents[2]
    search_roots.extend([backend_root.parent / "installer", backend_root.parent / "extension" / "icons"])
    for root in search_roots:
        for name in ("app.ico", "dqm.ico"):
            p = root / name
            if p.is_file():
                return p
    return None


def _hide_console_window_if_present() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)
    except Exception:
        pass


def run_system_tray() -> int:
    if sys.platform != "win32":
        start_backend()
        return 0

    _hide_console_window_if_present()
    tray_mutex = acquire_named_mutex(TRAY_MUTEX_NAME)
    if not tray_mutex:
        # Tray already active; just ensure backend is running cleanly
        start_backend()
        return 0

    register_tray_process()

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32

    WM_DESTROY = 0x0002
    WM_COMMAND = 0x0111
    WM_RBUTTONUP = 0x0205
    WM_LBUTTONDBLCLK = 0x0203
    WM_APP = 0x8000
    WM_TRAYICON = WM_APP + 20

    NIM_ADD = 0x00000000
    NIM_MODIFY = 0x00000001
    NIM_DELETE = 0x00000002
    NIF_MESSAGE = 0x00000001
    NIF_ICON = 0x00000002
    NIF_TIP = 0x00000004

    MF_STRING = 0x00000000
    MF_SEPARATOR = 0x00000800
    MF_CHECKED = 0x00000008
    MF_DISABLED = 0x00000002
    MF_GRAYED = 0x00000001
    TPM_RIGHTALIGN = 0x0008
    TPM_BOTTOMALIGN = 0x0020
    TPM_RETURNCMD = 0x0100
    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x0010
    IDI_APPLICATION = 32512
    MB_OK = 0x00000000
    MB_ICONINFORMATION = 0x00000040
    MB_ICONERROR = 0x00000010

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", ctypes.c_wchar * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", ctypes.c_wchar * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", ctypes.c_wchar * 64),
            ("dwInfoFlags", wintypes.DWORD),
        ]

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    state_lock = threading.Lock()
    transient_state: dict = {"override": None, "stop_event": threading.Event()}

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t

    hinstance = kernel32.GetModuleHandleW(None)
    ico_path = _find_icon_path()
    hicon = 0
    if ico_path:
        hicon = user32.LoadImageW(0, str(ico_path), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
    if not hicon:
        hicon = user32.LoadIconW(0, IDI_APPLICATION)

    hwnd_ref = {"hwnd": None}

    def _update_tooltip():
        hwnd = hwnd_ref["hwnd"]
        if not hwnd:
            return
        with state_lock:
            ov = transient_state["override"]
        st = get_backend_status(override_state=ov)
        tip = f"Salesforce DQM — {st['state']} (127.0.0.1:{st['port']})"
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_TIP
        nid.szTip = tip[:127]
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _run_async_action(ov_label: str, fn):
        def _worker():
            with state_lock:
                transient_state["override"] = ov_label
            _update_tooltip()
            try:
                fn()
            finally:
                with state_lock:
                    transient_state["override"] = None
                _update_tooltip()
        threading.Thread(target=_worker, daemon=True).start()

    def _show_status_dialog():
        with state_lock:
            ov = transient_state["override"]
        st = get_backend_status(override_state=ov)
        health = st.get("health") or {}
        lines = [
            f"Backend State: {st['state']}",
            f"Port: {st['port']}",
            f"Managed PID: {st.get('managedPid') or 'None'}",
            f"Active Org: {health.get('activeOrgId') or 'None'} ({health.get('environment') or 'DISCONNECTED'})",
            f"Uptime: {health.get('uptimeSeconds', 0)}s",
            f"Start at Windows Login: {'Enabled' if st.get('loginStartup') else 'Disabled'}",
        ]
        if st.get("error"):
            lines.append(f"\nError: {st['error']}")
        flags = MB_OK | (MB_ICONERROR if st["state"] == "Error" else MB_ICONINFORMATION)
        threading.Thread(
            target=lambda: user32.MessageBoxW(0, "\n".join(lines), "Salesforce DQM Backend Status", flags),
            daemon=True,
        ).start()

    def _show_context_menu(hwnd):
        with state_lock:
            ov = transient_state["override"]
        st = get_backend_status(override_state=ov)
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        try:
            user32.AppendMenuW(menu, MF_STRING | MF_DISABLED | MF_GRAYED, 0, f"Status: {st['state']}")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, IDM_OPEN_DQM, "Open DQM")
            user32.AppendMenuW(menu, MF_STRING, IDM_BACKEND_STATUS, "Backend Status")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            start_flags = MF_STRING | (MF_GRAYED if st["state"] in ("Running", "Starting") else 0)
            stop_flags = MF_STRING | (MF_GRAYED if st["state"] in ("Stopped", "Stopping") else 0)
            user32.AppendMenuW(menu, start_flags, IDM_START_BACKEND, "Start Backend")
            user32.AppendMenuW(menu, stop_flags, IDM_STOP_BACKEND, "Stop Backend")
            user32.AppendMenuW(menu, MF_STRING, IDM_RESTART_BACKEND, "Restart Backend")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            startup_flags = MF_STRING | (MF_CHECKED if get_login_startup() else 0)
            user32.AppendMenuW(menu, startup_flags, IDM_TOGGLE_STARTUP, "Start at Windows Login")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, IDM_EXIT_DQM, "Exit DQM")

            pt = POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            cmd = user32.TrackPopupMenu(menu, TPM_RIGHTALIGN | TPM_BOTTOMALIGN | TPM_RETURNCMD, pt.x, pt.y, 0, hwnd, None)
            if cmd == IDM_OPEN_DQM:
                threading.Thread(target=_open_dqm_browser, daemon=True).start()
            elif cmd == IDM_BACKEND_STATUS:
                _show_status_dialog()
            elif cmd == IDM_START_BACKEND:
                _run_async_action("Starting", start_backend)
            elif cmd == IDM_STOP_BACKEND:
                _run_async_action("Stopping", stop_backend)
            elif cmd == IDM_RESTART_BACKEND:
                _run_async_action("Starting", restart_backend)
            elif cmd == IDM_TOGGLE_STARTUP:
                set_login_startup(not get_login_startup())
            elif cmd == IDM_EXIT_DQM:
                with state_lock:
                    transient_state["override"] = "Stopping"
                _update_tooltip()
                transient_state["stop_event"].set()
                stop_backend()
                user32.DestroyWindow(hwnd)
        finally:
            user32.DestroyMenu(menu)

    def _wnd_proc(hwnd, msg, wparam, lparam):
        if msg == WM_TRAYICON:
            if lparam == WM_RBUTTONUP:
                _show_context_menu(hwnd)
            elif lparam == WM_LBUTTONDBLCLK:
                threading.Thread(target=_open_dqm_browser, daemon=True).start()
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    wndproc_cb = WNDPROC(_wnd_proc)
    class_name = "DigiCloudSalesforceDQMTrayClass"
    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.lpfnWndProc = wndproc_cb
    wc.hInstance = hinstance
    wc.hIcon = hicon
    wc.lpszClassName = class_name
    user32.RegisterClassExW(ctypes.byref(wc))

    hwnd = user32.CreateWindowExW(0, class_name, "Salesforce DQM Tray", 0, 0, 0, 0, 0, 0, 0, hinstance, None)
    hwnd_ref["hwnd"] = hwnd

    nid = NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
    nid.hWnd = hwnd
    nid.uID = 1
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = WM_TRAYICON
    nid.hIcon = hicon
    nid.szTip = "Salesforce DQM — Starting"
    shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    # Ensure managed backend starts automatically when tray opens
    _run_async_action("Starting", start_backend)

    def _status_poller():
        while not transient_state["stop_event"].is_set():
            _update_tooltip()
            transient_state["stop_event"].wait(3.0)

    threading.Thread(target=_status_poller, daemon=True).start()

    msg_struct = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg_struct), 0, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg_struct))
            user32.DispatchMessageW(ctypes.byref(msg_struct))
    finally:
        transient_state["stop_event"].set()
        del_nid = NOTIFYICONDATAW()
        del_nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        del_nid.hWnd = hwnd
        del_nid.uID = 1
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(del_nid))
        unregister_tray_process()
        release_named_mutex(tray_mutex)
    return 0
