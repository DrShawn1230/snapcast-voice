# -*- coding: utf-8 -*-
"""
SnapCast V2 — Hardened Windows Native OS Driver (Zero-Dependency ctypes)
========================================================================
Security & Reliability Hardening (V2):
  - Explicit 64-bit ctypes argtypes/restype (zero handle truncation)
  - Pure Win32 clipboard via ctypes (removes thread-unsafe tkinter.Tk())
  - Clipboard-preserving Unicode typing via SendInput + proper Enter for '\\n'
  - Safe SendInput hotkeys with KEYEVENTF_EXTENDEDKEY, full OEM VK_MAP, try/finally keyup
  - Zero shell=True command injection; safe app discovery (open windows -> Start Menu/Desktop .lnk -> App Paths -> aliases)
  - Background target-window tracker ignoring SnapCast's own PID (never steals focus!)
  - Region-aware scrolling (left/center/right/top/bottom/cursor)
  - Multi-monitor virtual screen capture (SM_XVIRTUALSCREEN + all_screens=True)
  - Strict Safety Guard blocking destructive hotkeys/shell commands unless explicitly confirmed
  - Emergency abort event (Esc x2)
"""

from __future__ import annotations

import base64
import ctypes
import glob
import io
import os
import re
import subprocess
import threading
import time
from ctypes import wintypes
from typing import Any, Dict, List, Optional, Tuple

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
gdi32 = ctypes.windll.gdi32
try:
    dwmapi = ctypes.windll.dwmapi
except Exception:
    dwmapi = None

# Make process DPI-aware so cursor & crop coordinates match physical screen pixels
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Explicit 64-bit Win32 Function Signatures (prevents handle truncation)
# ---------------------------------------------------------------------------

class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
user32.SetWindowRgn.restype = ctypes.c_int
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL
user32.GetLastActivePopup.argtypes = [wintypes.HWND]
user32.GetLastActivePopup.restype = wintypes.HWND
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.MonitorFromPoint.argtypes = [_POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HMONITOR
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.LoadImageW.restype = wintypes.HANDLE
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.ReleaseCapture.argtypes = []
user32.ReleaseCapture.restype = wintypes.BOOL
gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", _RECT),
    ]


user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GUITHREADINFO)]
user32.GetGUIThreadInfo.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardSequenceNumber.argtypes = []
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.restype = wintypes.HGLOBAL

# ---------------------------------------------------------------------------
# Constants, Locks, Abort Event, Target Window Tracker
# ---------------------------------------------------------------------------

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080

_SELF_PID = os.getpid()
_CLIP_LOCK = threading.Lock()
_ACTION_LOCK = threading.Lock()
_TARGET_LOCK = threading.Lock()
_ABORT_EVENT = threading.Event()
_LAST_TARGET: Dict[str, Any] = {"hwnd": 0, "app": "unknown.exe", "title": "", "rect": [0, 0, 1920, 1080]}

_APP_INDEX_CACHE: Optional[Dict[str, str]] = None
_APP_INDEX_TS: float = 0.0

# Virtual-Key Map (complete including OEM punctuation)
VK_MAP: Dict[str, int] = {
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "meta": 0x5B,
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
    "vol_mute": 0xAD, "vol_down": 0xAE, "vol_up": 0xAF,
    "media_play": 0xB3, "media_next": 0xB0, "media_prev": 0xB1,
    "printscreen": 0x2C, "prtsc": 0x2C, "capslock": 0x14,
    # OEM keys
    "=": 0xBB, "+": 0xBB, "plus": 0xBB, "equal": 0xBB,
    "-": 0xBD, "minus": 0xBD,
    ",": 0xBC, "comma": 0xBC,
    ".": 0xBE, "period": 0xBE, "dot": 0xBE,
    "/": 0xBF, "slash": 0xBF,
    ";": 0xBA, "semicolon": 0xBA,
    "`": 0xC0, "backtick": 0xC0,
    "[": 0xDB, "]": 0xDD, "\\": 0xDC, "backslash": 0xDC, "'": 0xDE,
}
for _i in range(1, 13):
    VK_MAP[f"f{_i}"] = 0x6F + _i
for _ch in "abcdefghijklmnopqrstuvwxyz":
    VK_MAP[_ch] = ord(_ch.upper())
for _d in "0123456789":
    VK_MAP[_d] = ord(_d)

_EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C}

# ---------------------------------------------------------------------------
# Strict Safety Guard (Protects Company PC!)
# ---------------------------------------------------------------------------

_GUARDED_COMBOS = {
    frozenset({"shift", "del"}): "Permanently delete item bypassing Recycle Bin (Shift+Del)",
    frozenset({"shift", "delete"}): "Permanently delete item bypassing Recycle Bin (Shift+Delete)",
    frozenset({"ctrl", "shift", "del"}): "Clear browser/system data (Ctrl+Shift+Del)",
    frozenset({"ctrl", "shift", "delete"}): "Clear browser/system data (Ctrl+Shift+Delete)",
    frozenset({"win", "l"}): "Lock Windows workstation (Win+L)",
    frozenset({"win", "r"}): "Open Windows Run command dialog (Win+R)",
    frozenset({"win", "x"}): "Open Windows Power User menu (Win+X)",
    frozenset({"ctrl", "alt", "del"}): "System security screen (Ctrl+Alt+Del)",
    frozenset({"ctrl", "alt", "delete"}): "System security screen (Ctrl+Alt+Delete)",
    frozenset({"ctrl", "shift", "esc"}): "Open Task Manager (Ctrl+Shift+Esc)",
}

_SHELL_APPS = {"cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe", "wt", "windowsterminal.exe", "regedit", "regedit.exe", "shutdown", "format", "diskpart", "taskkill"}


def parse_hotkey_combo(combo: str) -> List[str]:
    """Parse hotkey string cleanly without breaking 'ctrl+-' or 'ctrl++'."""
    raw = str(combo or "").strip().lower()
    if not raw:
        raise ValueError("Empty hotkey combo")
    tokens: List[str] = []
    i = 0
    n = len(raw)
    while i < n:
        while i < n and raw[i] in " \t":
            i += 1
        if i >= n:
            break
        # Handle trailing '+' or '-' key after '+' separator (e.g. 'ctrl++', 'ctrl+-')
        if raw[i] == "+":
            if i == n - 1 or (i + 1 < n and raw[i + 1] in "+ "):
                tokens.append("+")
            i += 1
            continue
        j = i
        while j < n and raw[j] != "+":
            j += 1
        tok = raw[i:j].strip()
        if tok:
            tokens.append(tok)
        i = j + 1
        if i == n and raw.endswith("+"):
            tokens.append("+")
    if not tokens:
        raise ValueError(f"Invalid hotkey combo: {combo}")
    for t in tokens:
        if t not in VK_MAP:
            raise ValueError(f"Unsupported key '{t}' in combo '{combo}'")
    return tokens


def check_steps_safety(steps: List[Dict[str, Any]], target_app: str = "") -> Optional[str]:
    """
    Return a human-readable warning string if any step is destructive/privileged
    and requires explicit user confirmation. Returns None if completely safe.
    """
    low_target = str(target_app or "").lower()
    for step in (steps or []):
        kind = str(step.get("kind") or "").lower()
        args = step.get("args") if isinstance(step.get("args"), dict) else {}
        if kind == "hotkey":
            combo = str(args.get("combo") or "")
            try:
                toks = parse_hotkey_combo(combo)
            except Exception:
                continue
            norm_set = frozenset("ctrl" if t == "control" else ("esc" if t == "escape" else ("win" if t == "meta" else t)) for t in toks)
            if norm_set in _GUARDED_COMBOS:
                return _GUARDED_COMBOS[norm_set]
        elif kind == "launch":
            app = str(args.get("app") or "").strip().lower()
            base = os.path.basename(app)
            if app in _SHELL_APPS or base in _SHELL_APPS or any(ch in app for ch in "&|;><`$"):
                return f"Launch privileged/shell target '{app}'"
        elif kind == "type":
            if low_target in _SHELL_APPS:
                return f"Automated typing into terminal/shell window ({low_target})"
    return None


def trigger_abort() -> None:
    _ABORT_EVENT.set()


def clear_abort() -> None:
    _ABORT_EVENT.clear()


def is_aborted() -> bool:
    return _ABORT_EVENT.is_set()


# ---------------------------------------------------------------------------
# Window Inspection, Target Tracking & Multi-Monitor Capture
# ---------------------------------------------------------------------------

def get_cursor_pos() -> Tuple[int, int]:
    pt = _POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def _proc_name_for_pid(pid: int) -> str:
    if not pid:
        return "unknown.exe"
    hproc = kernel32.OpenProcess(0x1000, False, pid)
    if not hproc:
        return "unknown.exe"
    try:
        pbuf = ctypes.create_unicode_buffer(512)
        sz = wintypes.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(sz)):
            return os.path.basename(pbuf.value).lower()
    finally:
        kernel32.CloseHandle(hproc)
    return "unknown.exe"


def _window_rect(hwnd: int) -> List[int]:
    r = _RECT()
    if hwnd and user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return [int(r.left), int(r.top), int(r.right), int(r.bottom)]
    return [0, 0, int(user32.GetSystemMetrics(0) or 1920), int(user32.GetSystemMetrics(1) or 1080)]


def _is_window_cloaked(hwnd: int) -> bool:
    if dwmapi is None:
        return False
    try:
        cloaked = ctypes.c_int(0)
        res = dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        return res == 0 and cloaked.value != 0
    except Exception:
        return False


_DESKTOP_CLASSES = {"progman", "workerw", "shell_traywnd", "shell_secondarytraywnd"}


def _is_desktop_shell_hwnd(hwnd: int) -> bool:
    if not hwnd:
        return True
    cbuf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, cbuf, 128)
    return cbuf.value.strip().lower() in _DESKTOP_CLASSES


_TRANSIENT_POPUP_CLASSES = {"#32768", "combolbox", "tooltips_class32"}


def get_window_class_name(hwnd: int) -> str:
    if not hwnd:
        return ""
    cbuf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, cbuf, 128)
    return cbuf.value.strip().lower()


def poll_foreground_target() -> Dict[str, Any]:
    """
    Visibility-Aware Target Tracker (Innovation #1):
      - Tracks the active non-SnapCast window + Win32 class_name (#32770, cabinetwclass, etc.).
      - Uses locale-independent GetClassNameW for Desktop/Taskbar detection.
      - Skips transient popup menus (#32768, ComboLBox) so open dropdowns stay intact.
      - Checks IsIconic & DWMWA_CLOAKED: never resurrects minimized or virtual-desktop-cloaked windows!
    """
    hwnd = int(user32.GetForegroundWindow() or 0)
    cx, cy = get_cursor_pos()
    sw, sh = get_screen_size()
    if hwnd:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value and pid.value != _SELF_PID:
            cls = get_window_class_name(hwnd)
            if cls in _DESKTOP_CLASSES:
                with _TARGET_LOCK:
                    _LAST_TARGET.update({"hwnd": 0, "app": "desktop", "title": "Desktop", "class_name": cls, "rect": [0, 0, sw, sh]})
            elif cls not in _TRANSIENT_POPUP_CLASSES:
                tbuf = ctypes.create_unicode_buffer(512)
                user32.GetWindowTextW(hwnd, tbuf, 512)
                title = tbuf.value.strip()
                app = _proc_name_for_pid(pid.value)
                if title and not user32.IsIconic(hwnd) and not _is_window_cloaked(hwnd):
                    rect = _window_rect(hwnd)
                    with _TARGET_LOCK:
                        _LAST_TARGET.update({"hwnd": hwnd, "app": app, "title": title, "class_name": cls, "rect": rect})
    with _TARGET_LOCK:
        cached_hwnd = int(_LAST_TARGET.get("hwnd") or 0)
        if cached_hwnd and (
            not user32.IsWindow(cached_hwnd)
            or user32.IsIconic(cached_hwnd)
            or not user32.IsWindowVisible(cached_hwnd)
            or _is_window_cloaked(cached_hwnd)
        ):
            _LAST_TARGET.update({"hwnd": 0, "app": "desktop", "title": "Desktop", "class_name": "", "rect": [0, 0, sw, sh]})
        snap = dict(_LAST_TARGET)
        snap.setdefault("class_name", "")
    snap["cursor"] = [cx, cy]
    return snap


def get_foreground_context() -> Dict[str, Any]:
    """Return the active target window context (automatically excluding SnapCast itself)."""
    return poll_foreground_target()


def list_open_windows(limit: int = 16) -> List[Dict[str, Any]]:
    """List visible, non-cloaked top-level user windows (excluding SnapCast)."""
    out: List[Dict[str, Any]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lp):
        if len(out) >= limit:
            return False
        if not user32.IsWindowVisible(hwnd):
            return True
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex & WS_EX_TOOLWINDOW:
            return True
        if _is_window_cloaked(hwnd):
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == _SELF_PID:
            return True
        tbuf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, tbuf, 256)
        title = tbuf.value.strip()
        if not title:
            return True
        app = _proc_name_for_pid(pid.value)
        if app in ("textinputhost.exe", "applicationframehost.exe") and title in ("Microsoft Text Input Application",):
            return True
        out.append({"hwnd": int(hwnd), "app": app, "title": title})
        return True

    user32.EnumWindows(_cb, 0)
    return out


def restore_window_focus(hwnd: int, allow_unminimize: bool = False) -> bool:
    """
    Safely bring a target HWND to foreground.
    - NEVER resurrects a minimized/hidden/cloaked window unless allow_unminimize=True!
    - Preserves active popups/dropdowns belonging to the same PID (never collapses open menus).
    - Redirects disabled parent windows to their active modal popup (#32770) via GetLastActivePopup.
    """
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    # Redirect to active modal popup (e.g. #32770 Open/Save dialog disabling parent)
    try:
        popup = int(user32.GetLastActivePopup(hwnd) or 0)
        if popup and popup != hwnd and user32.IsWindow(popup) and user32.IsWindowVisible(popup):
            hwnd = popup
    except Exception:
        pass
    if not allow_unminimize and (not user32.IsWindowVisible(hwnd) or _is_window_cloaked(hwnd)):
        return False
    if user32.IsIconic(hwnd):
        if not allow_unminimize:
            return False
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE only when explicitly requested
    cur_fg = int(user32.GetForegroundWindow() or 0)
    if cur_fg == hwnd:
        return True
    # If foreground is already a popup/dropdown/modal of the same PID, don't steal focus back to parent!
    if cur_fg and not allow_unminimize:
        fg_pid = wintypes.DWORD(0)
        tgt_pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(cur_fg, ctypes.byref(fg_pid))
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(tgt_pid))
        if fg_pid.value and fg_pid.value == tgt_pid.value and fg_pid.value != _SELF_PID:
            return True
    fg_tid = user32.GetWindowThreadProcessId(cur_fg, None) if cur_fg else 0
    cur_tid = kernel32.GetCurrentThreadId()
    attached = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.05)
        return int(user32.GetForegroundWindow() or 0) == hwnd
    finally:
        if attached:
            user32.AttachThreadInput(cur_tid, fg_tid, False)


def capture_patch_bytes(x: int, y: int, radius: int = 64) -> Optional[bytes]:
    """Capture a tiny 128x128 grayscale patch around (x, y) for Post-Click Visual Diff verification."""
    try:
        from PIL import ImageGrab
        vx = user32.GetSystemMetrics(76)
        vy = user32.GetSystemMetrics(77)
        vw = user32.GetSystemMetrics(78) or user32.GetSystemMetrics(0) or 1920
        vh = user32.GetSystemMetrics(79) or user32.GetSystemMetrics(1) or 1080
        x0 = max(vx, min(vx + vw - 2 * radius, int(x) - radius))
        y0 = max(vy, min(vy + vh - 2 * radius, int(y) - radius))
        img = ImageGrab.grab(bbox=(x0, y0, x0 + 2 * radius, y0 + 2 * radius), all_screens=True).convert("L").resize((32, 32))
        return img.tobytes()
    except Exception:
        return None


def capture_window_thumb_bytes(rect: Optional[List[int]]) -> Optional[bytes]:
    """Capture a tiny 64x64 grayscale thumbnail of the target window (catches out-of-patch canvas/tab changes!)."""
    try:
        from PIL import ImageGrab
        if not rect or len(rect) != 4:
            return None
        l, t, r, b = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
        if r - l < 60 or b - t < 40:
            return None
        img = ImageGrab.grab(bbox=(l, t, r, b), all_screens=True).convert("L").resize((64, 64))
        return img.tobytes()
    except Exception:
        return None


def verify_ui_changed(
    before_patch: Optional[bytes],
    before_hwnd: int,
    before_title: str,
    x: int,
    y: int,
    min_diff: float = 4.0,
    before_win_thumb: Optional[bytes] = None,
    target_rect: Optional[List[int]] = None,
) -> bool:
    """
    Post-Click Visual Diff Verification (Innovation #3, Hardened):
      - Handles Desktop mode (before_hwnd==0) without false positives from WorkerW/Progman focus!
      - Checks BOTH local patch (mad >= 4.0, ignores subtle hover) AND window-wide thumbnail (mad >= 1.5, catches tab/canvas updates!)
      - Fails CLOSED (returns False) if capture failed and no window change occurred.
    """
    cur_fg = int(user32.GetForegroundWindow() or 0)
    if cur_fg and cur_fg != before_hwnd:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(cur_fg, ctypes.byref(pid))
        if pid.value != _SELF_PID:
            if before_hwnd != 0 or not _is_desktop_shell_hwnd(cur_fg):
                return True
    if before_hwnd != 0 and cur_fg == before_hwnd:
        tbuf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(cur_fg, tbuf, 256)
        if tbuf.value.strip() != before_title:
            return True
    if before_patch:
        after_patch = capture_patch_bytes(x, y)
        if after_patch and len(after_patch) == len(before_patch):
            mad = sum(abs(a - b) for a, b in zip(before_patch, after_patch)) / float(len(before_patch))
            if mad >= min_diff:
                return True
    if before_win_thumb and target_rect:
        after_win = capture_window_thumb_bytes(target_rect)
        if after_win and len(after_win) == len(before_win_thumb):
            w_mad = sum(abs(a - b) for a, b in zip(before_win_thumb, after_win)) / float(len(before_win_thumb))
            if w_mad >= 1.5:
                return True
    return False


def capture_cursor_crop_b64(size: int = 320) -> Optional[str]:
    """Capture a ~320x320 JPEG around cursor, multi-monitor & negative-coord safe."""
    try:
        from PIL import ImageGrab
        cx, cy = get_cursor_pos()
        half = size // 2
        vx = user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
        vy = user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
        vw = user32.GetSystemMetrics(78) or user32.GetSystemMetrics(0)
        vh = user32.GetSystemMetrics(79) or user32.GetSystemMetrics(1)
        x0 = max(vx, min(vx + vw - size, cx - half))
        y0 = max(vy, min(vy + vh - size, cy - half))
        img = ImageGrab.grab(bbox=(x0, y0, x0 + size, y0 + size), all_screens=True)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=78)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return None


def get_screen_size() -> Tuple[int, int]:
    return int(user32.GetSystemMetrics(0) or 1920), int(user32.GetSystemMetrics(1) or 1080)


def get_monitor_work_area_and_scale(hwnd: int = 0) -> Tuple[Tuple[int, int, int, int], float]:
    """
    Return ((work_left, work_top, work_right, work_bottom), dpi_scale) in physical pixels
    for the monitor hosting `hwnd` (or primary monitor if hwnd == 0).
    """
    sw, sh = get_screen_size()
    work = (0, 0, sw, sh)
    scale = 1.0
    try:
        if hwnd and user32.IsWindow(hwnd):
            hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        else:
            hmon = user32.MonitorFromPoint(_POINT(0, 0), 1)  # MONITOR_DEFAULTTOPRIMARY
        if hmon:
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r = mi.rcWork
                work = (int(r.left), int(r.top), int(r.right), int(r.bottom))
            # Per-monitor DPI (Windows 8.1+ / 10 / 11)
            dpi_val = 0
            if hwnd and hasattr(user32, "GetDpiForWindow"):
                try:
                    dpi_val = int(user32.GetDpiForWindow(wintypes.HWND(hwnd)) or 0)
                except Exception:
                    dpi_val = 0
            if not dpi_val:
                try:
                    dx = wintypes.UINT(0)
                    dy = wintypes.UINT(0)
                    if ctypes.windll.shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0 and dx.value:
                        dpi_val = int(dx.value)
                except Exception:
                    pass
            if not dpi_val and hasattr(user32, "GetDpiForSystem"):
                try:
                    dpi_val = int(user32.GetDpiForSystem() or 96)
                except Exception:
                    dpi_val = 96
            if dpi_val >= 96:
                scale = dpi_val / 96.0
    except Exception:
        pass
    return work, scale


def find_own_window_hwnd(title_prefix: str = "") -> int:
    """Find our own process's actual visible, non-minimized main window HWND."""
    fg = int(user32.GetForegroundWindow() or 0)
    if fg:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        if pid.value == _SELF_PID and user32.IsWindowVisible(fg) and not user32.IsIconic(fg):
            r = _RECT()
            if user32.GetWindowRect(fg, ctypes.byref(r)) and (r.right - r.left) >= 120 and (r.bottom - r.top) >= 24:
                return fg

    best = [0, 0]  # [hwnd, area]

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value != _SELF_PID:
            return True
        r = _RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(r)):
            w = int(r.right - r.left)
            h = int(r.bottom - r.top)
            if w >= 120 and h >= 24:
                area = w * h
                if area > best[1]:
                    best[0], best[1] = int(hwnd), area
        return True

    user32.EnumWindows(_cb, 0)
    return best[0]


def set_exclude_from_capture(exclude: bool = True) -> bool:
    """
    Toggle WDA_EXCLUDEFROMCAPTURE (0x11) on SnapCast's own window:
      - exclude=True (Dynamic Island): stays 100% visible to the user while invisible to OCR/VLM captures.
      - exclude=False (Console Panel): WDA_NONE (0x00) so user PrintScreen / Snipping Tool captures SnapCast normally!
    """
    hwnd = find_own_window_hwnd()
    if not hwnd:
        return False
    try:
        if os.environ.get("SNAPCAST_ALLOW_CAPTURE") == "1":
            exclude = False
        affinity = 0x00000011 if exclude else 0x00000000
        return bool(user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), affinity))
    except Exception:
        return False


def move_own_window_by(dx_log: float, dy_log: float) -> bool:
    """Smoothly offset SnapCast's own HWND by (dx_log, dy_log) CSS logical pixels via SetWindowPos."""
    hwnd = find_own_window_hwnd()
    if not hwnd:
        return False
    r = _RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    _, scale = get_monitor_work_area_and_scale(hwnd)
    dx_phys = int(round(float(dx_log) * scale))
    dy_phys = int(round(float(dy_log) * scale))
    if dx_phys == 0 and dy_phys == 0:
        return True
    SWP_NOSIZE = 0x0001
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    return bool(user32.SetWindowPos(
        wintypes.HWND(hwnd), None,
        int(r.left) + dx_phys, int(r.top) + dy_phys, 0, 0,
        SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
    ))


def position_own_window(w_log: int, h_log: int, top_margin_log: int = 10, topmost: bool = True) -> bool:
    """
    Atomically move & resize SnapCast's HWND to exact top-center of its current monitor
    using physical pixels (zero pywebview double-scaling, zero focus stealing via SWP_NOACTIVATE).
    """
    hwnd = find_own_window_hwnd()
    if not hwnd:
        return False
    (wl, wt, wr, wb), scale = get_monitor_work_area_and_scale(hwnd)
    w_phys = max(120, int(round(w_log * scale)))
    h_phys = max(24, int(round(h_log * scale)))
    x_phys = wl + max(0, (wr - wl - w_phys) // 2)
    y_phys = wt + int(round(top_margin_log * scale))
    HWND_TOPMOST = wintypes.HWND(-1)
    HWND_NOTOPMOST = wintypes.HWND(-2)
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040
    return bool(user32.SetWindowPos(
        wintypes.HWND(hwnd),
        HWND_TOPMOST if topmost else HWND_NOTOPMOST,
        x_phys, y_phys, w_phys, h_phys,
        SWP_NOACTIVATE | SWP_SHOWWINDOW,
    ))


def start_global_escape_watcher(on_abort=None) -> None:
    """Background watcher detecting double-tap Esc globally (even when SnapCast lacks focus)."""
    def _loop():
        VK_ESCAPE = 0x1B
        prev_down = False
        last_tap = 0.0
        while True:
            try:
                down = bool(user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
                if down and not prev_down:
                    now = time.monotonic()
                    if (now - last_tap) <= 0.45:
                        request_abort()
                        last_tap = 0.0
                        if callable(on_abort):
                            try:
                                on_abort()
                            except Exception:
                                pass
                    else:
                        last_tap = now
                prev_down = down
            except Exception:
                pass
            time.sleep(0.03)
    threading.Thread(target=_loop, daemon=True).start()


def apply_own_window_icon(ico_path: str) -> bool:
    """Apply SnapCast's own .ico to its Win32 window & taskbar button."""
    if not os.path.isfile(ico_path):
        return False
    hwnd = find_own_window_hwnd()
    if not hwnd:
        return False
    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x00000010
    WM_SETICON = 0x0080
    h_big = user32.LoadImageW(None, ico_path, IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
    h_small = user32.LoadImageW(None, ico_path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
    if h_big:
        user32.SendMessageW(hwnd, WM_SETICON, 1, h_big)
    if h_small:
        user32.SendMessageW(hwnd, WM_SETICON, 0, h_small)
    return bool(h_big or h_small)


def set_window_pill_region(pill: bool) -> bool:
    """
    Physically clip SnapCast's Win32 window into a true rounded translucent pill
    with ZERO rectangular DWM frame/halo!
    """
    hwnd = find_own_window_hwnd()
    if not hwnd:
        return False
    WS_EX_LAYERED = 0x00080000
    LWA_ALPHA = 0x00000002
    ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if not (ex & WS_EX_LAYERED):
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED)
    if not pill:
        if dwmapi is not None:
            try:
                ncp = ctypes.c_int(0)  # DWMNCRP_USEWINDOWSTYLE
                dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 2, ctypes.byref(ncp), ctypes.sizeof(ncp))
                pref = ctypes.c_int(0)  # DWMWCP_DEFAULT
                dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, ctypes.byref(pref), ctypes.sizeof(pref))
                def_border = ctypes.c_int(0xFFFFFFFF)  # DWMWA_COLOR_DEFAULT
                dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 34, ctypes.byref(def_border), ctypes.sizeof(def_border))
            except Exception:
                pass
        user32.SetWindowRgn(wintypes.HWND(hwnd), None, True)
        user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
        return True
    # Disable DWM non-client rectangular frame/shadow so ONLY the rounded pill exists on screen!
    if dwmapi is not None:
        try:
            ncp = ctypes.c_int(1)  # DWMNCRP_DISABLED (kills rectangular DWM frame/halo!)
            dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 2, ctypes.byref(ncp), ctypes.sizeof(ncp))
            pref = ctypes.c_int(1)  # DWMWCP_DONOTROUND
            dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, ctypes.byref(pref), ctypes.sizeof(pref))
            no_border = ctypes.c_int(0xFFFFFFFE)  # DWMWA_COLOR_NONE
            dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 34, ctypes.byref(no_border), ctypes.sizeof(no_border))
        except Exception:
            pass
    r = _RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    w = max(40, int(r.right - r.left))
    h = max(24, int(r.bottom - r.top))
    rgn = gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, h, h)
    if rgn:
        if user32.SetWindowRgn(wintypes.HWND(hwnd), wintypes.HRGN(rgn), True) == 0:
            gdi32.DeleteObject(rgn)
            return False
        user32.SetLayeredWindowAttributes(hwnd, 0, 232, LWA_ALPHA)
        return True
    return False


def capture_window_b64(rect: Optional[List[int]] = None, max_w: int = 640, quality: int = 65) -> Optional[str]:
    """
    Capture ONLY the active target window (resized to <=640px JPEG q=65) for fast See-Once VLM grounding.
    Used ONLY on Run #1 compile (~550 tokens, ~1s); Run #2+ replays cached click_rel(rx, ry) at 0 Tokens!
    """
    try:
        from PIL import Image, ImageGrab
        r = rect if (rect and len(rect) == 4) else (get_foreground_context().get("rect") or [0, 0, 1920, 1080])
        l, t, ri, b = int(r[0]), int(r[1]), int(r[2]), int(r[3])
        if ri - l < 40 or b - t < 40:
            return None
        img = ImageGrab.grab(bbox=(l, t, ri, b), all_screens=True)
        if img.width > max_w:
            nh = max(1, int(img.height * (max_w / float(img.width))))
            img = img.resize((max_w, nh), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Thread-Safe Pure Win32 Clipboard (Zero tkinter!)
# ---------------------------------------------------------------------------

def get_clipboard_seq() -> int:
    return int(user32.GetClipboardSequenceNumber() or 0)


def get_clipboard_text() -> str:
    with _CLIP_LOCK:
        for _ in range(5):
            if user32.OpenClipboard(None):
                try:
                    hdata = user32.GetClipboardData(CF_UNICODETEXT)
                    if not hdata:
                        return ""
                    ptr = kernel32.GlobalLock(hdata)
                    if not ptr:
                        return ""
                    try:
                        return ctypes.wstring_at(ptr)
                    finally:
                        kernel32.GlobalUnlock(hdata)
                finally:
                    user32.CloseClipboard()
            time.sleep(0.02)
        return ""


def set_clipboard_text(text: str) -> bool:
    data = str(text or "")
    raw = (data + "\0").encode("utf-16-le")
    with _CLIP_LOCK:
        for _ in range(5):
            if user32.OpenClipboard(None):
                try:
                    user32.EmptyClipboard()
                    hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(raw))
                    if not hmem:
                        return False
                    ptr = kernel32.GlobalLock(hmem)
                    if not ptr:
                        kernel32.GlobalFree(hmem)
                        return False
                    ctypes.memmove(ptr, raw, len(raw))
                    kernel32.GlobalUnlock(hmem)
                    if not user32.SetClipboardData(CF_UNICODETEXT, hmem):
                        kernel32.GlobalFree(hmem)
                        return False
                    return True
                finally:
                    user32.CloseClipboard()
            time.sleep(0.02)
        return False


# ---------------------------------------------------------------------------
# Native OS Actions via SendInput (Safe, Reversible, Region-Aware)
# ---------------------------------------------------------------------------

def _send_vk(vk: int, key_up: bool = False) -> None:
    flags = (KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED_VKS else 0) | (KEYEVENTF_KEYUP if key_up else 0)
    inp = _INPUT(type=INPUT_KEYBOARD)
    inp.u.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def _send_unicode_char(ch: str) -> None:
    code = ord(ch)
    if code == 10:  # '\n' -> real Enter key!
        _send_vk(VK_MAP["enter"], key_up=False)
        time.sleep(0.015)
        _send_vk(VK_MAP["enter"], key_up=True)
        return
    if code == 13:
        return
    arr = (_INPUT * 2)()
    arr[0].type = INPUT_KEYBOARD
    arr[0].u.ki = _KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)
    arr[1].type = INPUT_KEYBOARD
    arr[1].u.ki = _KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
    user32.SendInput(2, arr, ctypes.sizeof(_INPUT))


def press_hotkey(combo: str) -> str:
    """Press a key combination safely via SendInput with guaranteed key-up in finally."""
    tokens = parse_hotkey_combo(combo)
    vks = [VK_MAP[t] for t in tokens]
    pressed: List[int] = []
    try:
        for vk in vks:
            _send_vk(vk, key_up=False)
            pressed.append(vk)
            time.sleep(0.015)
    finally:
        for vk in reversed(pressed):
            _send_vk(vk, key_up=True)
            time.sleep(0.012)
    return f"Pressed {'+'.join(tokens)}"


def move_cursor_to_region(region: str, target_rect: Optional[List[int]] = None) -> Tuple[int, int]:
    """Move cursor into a logical region of the active target window."""
    reg = str(region or "cursor").strip().lower()
    if reg in ("", "cursor", "here"):
        return get_cursor_pos()
    rect = target_rect
    if not rect or len(rect) != 4:
        ctx = get_foreground_context()
        rect = ctx.get("rect") or [0, 0, 1920, 1080]
    l, t, r, b = rect
    w = max(100, r - l)
    h = max(100, b - t)
    if reg in ("left", "sidebar", "left_pane", "nav"):
        x, y = l + int(w * 0.11), t + int(h * 0.52)
    elif reg in ("right", "right_pane"):
        x, y = l + int(w * 0.85), t + int(h * 0.52)
    elif reg in ("center", "middle", "main"):
        x, y = l + int(w * 0.52), t + int(h * 0.52)
    elif reg == "top":
        x, y = l + int(w * 0.50), t + int(h * 0.20)
    elif reg == "bottom":
        x, y = l + int(w * 0.50), t + int(h * 0.82)
    else:
        return get_cursor_pos()
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.03)
    return int(x), int(y)


def click_at_cursor(button: str = "left", double: bool = False, region: str = "cursor", target_rect: Optional[List[int]] = None) -> str:
    if region and region != "cursor":
        move_cursor_to_region(region, target_rect)
    down = MOUSEEVENTF_LEFTDOWN if button == "left" else MOUSEEVENTF_RIGHTDOWN
    up = MOUSEEVENTF_LEFTUP if button == "left" else MOUSEEVENTF_RIGHTUP
    for _ in range(2 if double else 1):
        arr = (_INPUT * 2)()
        arr[0].type = INPUT_MOUSE
        arr[0].u.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=down, time=0, dwExtraInfo=0)
        arr[1].type = INPUT_MOUSE
        arr[1].u.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=up, time=0, dwExtraInfo=0)
        user32.SendInput(2, arr, ctypes.sizeof(_INPUT))
        time.sleep(0.04)
    return f"{'Double-' if double else ''}{button}-clicked ({region})"


PREVIEW_MODE = "off"  # off | show (highlight, then click) | mark (highlight only, nothing is executed)


def set_preview_mode(mode: str) -> str:
    global PREVIEW_MODE
    PREVIEW_MODE = mode if mode in ("off", "show", "mark") else "off"
    return PREVIEW_MODE


def show_marker(x: int, y: int, label: str = "", ms: int = 800) -> None:
    """Draw a click-through target ring at physical screen (x, y) via a tiny helper process; blocks ~ms."""
    import subprocess
    import sys as _sys
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "overlay_marker.py")
    exe = _sys.executable
    pw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.isfile(pw):
        exe = pw
    try:
        subprocess.Popen([exe, script, str(int(x)), str(int(y)), str(int(ms)), label],
                         creationflags=0x08000000, close_fds=True)
        time.sleep(ms / 1000.0 + 0.15)
    except Exception:
        pass


def click_rel(rx: float, ry: float, button: str = "left", double: bool = False, target_rect: Optional[List[int]] = None) -> str:
    """Click normalized (rx, ry) in 0..1000 relative to the active target window (never self-clicks SnapCast!)."""
    rx_f = float(rx)
    ry_f = float(ry)
    if not (0.0 <= rx_f <= 1000.0 and 0.0 <= ry_f <= 1000.0):
        raise ValueError(f"click_rel coordinates out of range (0..1000): ({rx}, {ry})")
    rect = target_rect if (target_rect and len(target_rect) == 4) else (get_foreground_context().get("rect") or [0, 0, 1920, 1080])
    l, t, r, b = rect
    x = int(l + (r - l) * (rx_f / 1000.0))
    y = int(t + (b - t) * (ry_f / 1000.0))
    own_hwnd = find_own_window_hwnd()
    temporarily_pass_through = False
    old_ex = 0
    if own_hwnd:
        orect = _window_rect(own_hwnd)
        if orect[0] <= x <= orect[2] and orect[1] <= y <= orect[3]:
            WS_EX_TRANSPARENT = 0x00000020
            old_ex = user32.GetWindowLongW(own_hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(own_hwnd, GWL_EXSTYLE, old_ex | WS_EX_TRANSPARENT)
            temporarily_pass_through = True
            time.sleep(0.02)
    try:
        user32.SetCursorPos(x, y)
        time.sleep(0.04)
        if PREVIEW_MODE in ("show", "mark"):
            show_marker(x, y, label="Mark only" if PREVIEW_MODE == "mark" else "Click here", ms=1100 if PREVIEW_MODE == "mark" else 750)
            if PREVIEW_MODE == "mark":
                return f"Marked target ({int(rx_f)},{int(ry_f)}) -> ({x},{y}) — NOT clicked"
        click_at_cursor(button=button, double=double, region="cursor")
    finally:
        if temporarily_pass_through and own_hwnd:
            user32.SetWindowLongW(own_hwnd, GWL_EXSTYLE, old_ex)
    return f"{'Double-' if double else ''}{button}-clicked window ({int(rx_f)},{int(ry_f)}) -> ({x},{y})"


def scroll_at_cursor(amount: int = -360, region: str = "cursor", target_rect: Optional[List[int]] = None) -> str:
    """Positive = scroll up, negative = scroll down. Supports left/center/right pane & avoids scrolling over SnapCast!"""
    if region and region != "cursor":
        move_cursor_to_region(region, target_rect)
    elif target_rect and len(target_rect) == 4:
        cx, cy = get_cursor_pos()
        tl, tt, tr, tb = target_rect
        in_target = (tl <= cx <= tr and tt <= cy <= tb)
        in_own = False
        own_hwnd = find_own_window_hwnd()
        if own_hwnd:
            ol, ot, or_, ob = _window_rect(own_hwnd)
            in_own = (ol <= cx <= or_ and ot <= cy <= ob)
        if (not in_target) or in_own:
            move_cursor_to_region("center", target_rect)
    inp = _INPUT(type=INPUT_MOUSE)
    inp.u.mi = _MOUSEINPUT(
        dx=0, dy=0,
        mouseData=ctypes.c_uint32(int(amount)).value,
        dwFlags=MOUSEEVENTF_WHEEL,
        time=0, dwExtraInfo=0,
    )
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
    return f"Scrolled {'up' if amount > 0 else 'down'} ({region})"


def type_text(text: str, press_enter: bool = False) -> str:
    """
    Type Unicode text safely:
      - Short text (<=80 chars): uses SendInput KEYEVENTF_UNICODE (NEVER touches user clipboard,
        and converts '\\n' into real VK_RETURN!)
      - Long text (>80 chars): pastes via clipboard AND restores the user's previous clipboard!
    """
    s = str(text or "")
    has_trailing_nl = s.endswith("\n") or s.endswith("\r\n")
    if press_enter and not has_trailing_nl:
        s = s + "\n"
    if len(s) <= 80:
        for ch in s:
            if _ABORT_EVENT.is_set():
                raise InterruptedError("Aborted by user")
            _send_unicode_char(ch)
            time.sleep(0.004)
        return f"Typed {len(s)} chars (SendInput)"
    # Long text: backup clipboard, paste body without trailing \n, restore clipboard, then Enter
    body = s.rstrip("\r\n")
    prev_clip = get_clipboard_text()
    try:
        set_clipboard_text(body)
        time.sleep(0.06)
        press_hotkey("ctrl+v")
        time.sleep(0.16)
    finally:
        if prev_clip:
            set_clipboard_text(prev_clip)
    if press_enter or has_trailing_nl:
        time.sleep(0.04)
        press_hotkey("enter")
    return f"Pasted {len(body)} chars (clipboard restored)"


# ---------------------------------------------------------------------------
# Safe App Discovery & Launching (NO shell=True!)
# ---------------------------------------------------------------------------

_SAFE_BUILTIN_EXES: Dict[str, str] = {
    "notepad": r"C:\Windows\System32\notepad.exe",
    "记事本": r"C:\Windows\System32\notepad.exe",
    "calc": r"C:\Windows\System32\calc.exe",
    "calculator": r"C:\Windows\System32\calc.exe",
    "计算器": r"C:\Windows\System32\calc.exe",
    "explorer": r"C:\Windows\explorer.exe",
    "文件管理器": r"C:\Windows\explorer.exe",
    "资源管理器": r"C:\Windows\explorer.exe",
    "我的电脑": r"C:\Windows\explorer.exe",
    "this pc": r"C:\Windows\explorer.exe",
    "paint": r"C:\Windows\System32\mspaint.exe",
    "画图": r"C:\Windows\System32\mspaint.exe",
    "snippingtool": r"C:\Windows\System32\SnippingTool.exe",
}

_APP_SYNONYMS: Dict[str, List[str]] = {
    "edge": ["microsoft edge", "msedge", "edge"],
    "browser": ["microsoft edge", "google chrome", "msedge", "chrome"],
    "浏览器": ["microsoft edge", "google chrome", "msedge", "chrome"],
    "chrome": ["google chrome", "chrome"],
    "vscode": ["visual studio code", "code"],
    "wechat": ["wechat", "微信", "weixin"],
    "微信": ["微信", "wechat", "weixin"],
    "antigravity": ["antigravity", "anti-gravity"],
    "word": ["word", "winword"],
    "excel": ["excel"],
    "ppt": ["powerpoint", "powerpnt"],
}

_CLEAN_APP_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")


def _norm_app_key(s: str) -> str:
    return _CLEAN_APP_RE.sub("", str(s or "").lower())


def _get_desktop_dirs() -> List[str]:
    dirs: List[str] = []
    try:
        buf = ctypes.create_unicode_buffer(512)
        if ctypes.windll.shell32.SHGetFolderPathW(0, 0x0010, 0, 0, buf) == 0 and buf.value:
            dirs.append(buf.value)
    except Exception:
        pass
    for env_path in (
        r"%OneDrive%\Desktop",
        r"%OneDriveCommercial%\Desktop",
        r"%USERPROFILE%\OneDrive\Desktop",
        r"%USERPROFILE%\Desktop",
        r"C:\Users\Public\Desktop",
    ):
        p = os.path.expandvars(env_path)
        if p and "%" not in p and os.path.isdir(p) and p not in dirs:
            dirs.append(p)
    return dirs


def _build_app_index(force: bool = False) -> Dict[str, str]:
    """Index Start Menu .lnk, real Desktop (.lnk/.bat/.url including OneDrive), and Registry App Paths."""
    global _APP_INDEX_CACHE, _APP_INDEX_TS
    if not force and _APP_INDEX_CACHE is not None and (time.time() - _APP_INDEX_TS) < 300:
        return _APP_INDEX_CACHE
    idx: Dict[str, str] = {}
    # 1. Start Menu shortcuts
    start_dirs = [
        os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"),
        r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs",
    ]
    for d in start_dirs:
        if not os.path.isdir(d):
            continue
        for p in glob.glob(os.path.join(d, "**", "*.lnk"), recursive=True):
            stem = os.path.splitext(os.path.basename(p))[0]
            k = _norm_app_key(stem)
            if k and k not in idx:
                idx[k] = p
    # 2. Real Desktop items (handles OneDrive Desktop + .lnk / .bat / .url / .exe!)
    for d in _get_desktop_dirs():
        for ext in ("*.lnk", "*.bat", "*.url", "*.exe"):
            for p in glob.glob(os.path.join(d, ext)):
                stem = os.path.splitext(os.path.basename(p))[0]
                k = _norm_app_key(stem)
                if k and k not in idx:
                    idx[k] = p
    # 2. Registry App Paths
    try:
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths") as root:
                    i = 0
                    while True:
                        try:
                            sub = winreg.EnumKey(root, i)
                            i += 1
                            with winreg.OpenKey(root, sub) as sk:
                                val, _ = winreg.QueryValueEx(sk, "")
                            val = str(val or "").strip().strip('"')
                            if val and os.path.isfile(val):
                                k = _norm_app_key(os.path.splitext(sub)[0])
                                if k and k not in idx:
                                    idx[k] = val
                        except OSError:
                            break
            except OSError:
                continue
    except Exception:
        pass
    # 3. Common %LOCALAPPDATA%\Programs\<App>\<App>.exe (Electron apps like Antigravity/Cursor/VSCode)
    local_progs = os.path.expandvars(r"%LOCALAPPDATA%\Programs")
    if os.path.isdir(local_progs):
        for entry in os.listdir(local_progs):
            sub_dir = os.path.join(local_progs, entry)
            if os.path.isdir(sub_dir):
                for exe in glob.glob(os.path.join(sub_dir, "*.exe")):
                    stem = os.path.splitext(os.path.basename(exe))[0]
                    if stem.lower().startswith("unins"):
                        continue
                    k = _norm_app_key(stem)
                    if k and k not in idx:
                        idx[k] = exe
    _APP_INDEX_CACHE = idx
    _APP_INDEX_TS = time.time()
    return idx


_GENERIC_HOST_EXES = {"antigravity.exe", "code.exe", "cursor.exe", "explorer.exe", "chrome.exe", "msedge.exe", "firefox.exe", "windowsterminal.exe", "cmd.exe", "powershell.exe"}


def resolve_app_target(name: str, prefer_desktop: bool = False) -> Tuple[str, Any]:
    """
    Resolve an app name safely without shell=True:
      - If prefer_desktop=True (e.g. '打开桌面上的ARTM'), check real Desktop shortcuts FIRST!
      - Never falsely match an IDE/Explorer/Browser window just because its title contains a folder name!
    """
    raw = str(name or "").strip()
    if not raw:
        return "", None
    low = raw.lower()
    if re.fullmatch(r"[a-zA-Z]:\\?", raw):
        drv = raw[0].upper() + ":\\"
        if os.path.isdir(drv):
            return "folder", drv

    candidates = [low, _norm_app_key(raw)]
    for syn in _APP_SYNONYMS.get(low, []) + _APP_SYNONYMS.get(_norm_app_key(raw), []):
        candidates.append(syn)
        candidates.append(_norm_app_key(syn))

    # 0. If user explicitly asked for a Desktop item ("打开桌面上的 X" / "把桌面的 Foundation PPT 打开"),
    #    scan shortcuts, documents (.pptx/.docx/.xlsx/.pdf/.txt), AND folders on the real Desktop!
    if prefer_desktop:
        _DESKTOP_EXTS = ("*.lnk", "*.bat", "*.url", "*.exe", "*.pptx", "*.ppt", "*.docx", "*.doc", "*.xlsx", "*.xls", "*.pdf", "*.txt")
        _EXT_TYPE_HINTS = {
            "ppt": {".ppt", ".pptx"}, "pptx": {".ppt", ".pptx"}, "slides": {".ppt", ".pptx"}, "幻灯片": {".ppt", ".pptx"},
            "word": {".doc", ".docx"}, "docx": {".doc", ".docx"}, "文档": {".doc", ".docx"},
            "excel": {".xls", ".xlsx"}, "xlsx": {".xls", ".xlsx"}, "表格": {".xls", ".xlsx"},
            "pdf": {".pdf"},
        }
        q_tokens = [t for t in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{2,}", low) if t not in ("桌面", "桌面的", "桌面上的", "这个", "那个", "文件", "就是")]
        hint_exts: set = set()
        core_tokens: List[str] = []
        for t in q_tokens:
            if t in _EXT_TYPE_HINTS:
                hint_exts |= _EXT_TYPE_HINTS[t]
            else:
                core_tokens.append(t)
        best_desk_path = ""
        best_desk_score = 0.0
        for d in _get_desktop_dirs():
            entries: List[str] = []
            for ext in _DESKTOP_EXTS:
                entries.extend(glob.glob(os.path.join(d, ext)))
            try:
                for fn in os.listdir(d):
                    fp = os.path.join(d, fn)
                    if os.path.isdir(fp) and not fn.startswith("."):
                        entries.append(fp)
            except Exception:
                pass
            for p in entries:
                base = os.path.basename(p)
                stem, fext = os.path.splitext(base)
                fext_l = fext.lower()
                stem_k = _norm_app_key(stem)
                if not stem_k:
                    continue
                for c in candidates:
                    cn = _norm_app_key(c)
                    if len(cn) >= 2 and (
                        cn == stem_k
                        or (len(cn) >= 3 and (cn in stem_k or stem_k in cn) and (min(len(cn), len(stem_k)) / float(max(len(cn), len(stem_k)))) >= 0.70)
                    ):
                        return "path", p
                # Token + file-type matching (e.g. "Foundation PPT" -> "Foundation Slides.pptx")
                if core_tokens:
                    matched = sum(1 for t in core_tokens if len(t) >= 3 and t in stem_k)
                    if matched > 0:
                        sc = (matched / float(len(core_tokens))) + (0.25 if (hint_exts and fext_l in hint_exts) else 0.0)
                        if sc > best_desk_score:
                            best_desk_score = sc
                            best_desk_path = p
        if best_desk_path and best_desk_score >= 0.65:
            return "path", best_desk_path

    # 1. Check already open (or minimized) windows — NEVER hijack generic hosts OR the already-foreground window!
    cur_fg_hwnd = int(_LAST_TARGET.get("hwnd") or 0)
    wins = list_open_windows(limit=40)
    for w in wins:
        if cur_fg_hwnd and int(w["hwnd"]) == cur_fg_hwnd:
            continue
        wt_norm = _norm_app_key(w["title"])
        wa_norm = _norm_app_key(os.path.splitext(w["app"])[0])
        is_generic_host = w["app"].lower() in _GENERIC_HOST_EXES
        for c in candidates:
            cn = _norm_app_key(c)
            if len(cn) < 2:
                continue
            if cn == wa_norm or (len(wa_norm) >= 3 and wa_norm in cn):
                return "window", w
            if not is_generic_host and cn in wt_norm:
                return "window", w

    # 2. Safe built-in Windows exes
    for c in candidates:
        if c in _SAFE_BUILTIN_EXES and os.path.isfile(_SAFE_BUILTIN_EXES[c]):
            return "path", _SAFE_BUILTIN_EXES[c]

    # 3. Start Menu / Desktop / App Paths / LocalAppData
    idx = _build_app_index()
    for c in candidates:
        cn = _norm_app_key(c)
        if cn in idx:
            return "path", idx[cn]
    for c in candidates:
        cn = _norm_app_key(c)
        if len(cn) >= 3:
            for k, path in idx.items():
                if len(k) < 3:
                    continue
                if (cn in k or k in cn) and (min(len(cn), len(k)) / float(max(len(cn), len(k)))) >= 0.78:
                    return "path", path
    return "", None


def launch_app(name: str, prefer_desktop: bool = False) -> str:
    """Safely focus an existing window or launch a resolved local app (NO shell=True!)."""
    kind, target = resolve_app_target(name, prefer_desktop=prefer_desktop)
    if kind == "window":
        restore_window_focus(target["hwnd"], allow_unminimize=True)
        return f"Focused open window: {target['title'][:40]}"
    if kind == "folder":
        os.startfile(target)
        return f"Opened folder {target}"
    if kind == "path":
        if target.lower().endswith(".exe") and os.path.isfile(target):
            subprocess.Popen([target], shell=False)
        else:
            os.startfile(target)
        return f"Launched {os.path.basename(target)}"
    raise FileNotFoundError(f"App '{name}' not found in open windows, Start Menu, or installed App Paths")


def focus_window_by_keyword(keyword: str) -> str:
    """Bring the first visible non-SnapCast window matching synonym, title, OR exe name to foreground."""
    raw = str(keyword or "").strip()
    kw = _norm_app_key(raw)
    if not kw:
        raise ValueError("Empty window keyword")
    cands = [kw]
    for syn in _APP_SYNONYMS.get(raw.lower(), []) + _APP_SYNONYMS.get(kw, []):
        sn = _norm_app_key(syn)
        if sn and sn not in cands:
            cands.append(sn)
    for w in list_open_windows(limit=40):
        wt = _norm_app_key(w["title"])
        wa = _norm_app_key(w["app"])
        if any(c in wt or c in wa for c in cands):
            restore_window_focus(w["hwnd"], allow_unminimize=True)
            return f"Focused '{w['title'][:40]}' ({w['app']})"
    raise ValueError(f"No open window matching '{keyword}'")


def _is_focused_control_edit(hwnd: int) -> bool:
    """Check if the currently focused child control inside `hwnd`'s thread is an Edit box."""
    try:
        tid = user32.GetWindowThreadProcessId(hwnd, None)
        if not tid:
            return False
        gti = _GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(_GUITHREADINFO)
        if user32.GetGUIThreadInfo(tid, ctypes.byref(gti)) and gti.hwndFocus:
            return get_window_class_name(int(gti.hwndFocus)) == "edit"
    except Exception:
        pass
    return False


def open_drive(drive_letter: str, target_ctx: Optional[Dict[str, Any]] = None) -> str:
    """
    Context-Aware Drive Navigation:
      - Inside a Windows Open/Save dialog (#32770): navigate IN-PLACE via Alt+D (address bar,
        verified Edit control) with Alt+N (File Name box) fallback + Unicode path + Enter.
      - Inside an open File Explorer (CabinetWClass): navigate IN-PLACE via Ctrl+L + Unicode path + Enter.
      - Anywhere else: launch File Explorer at X:\\ via os.startfile.
    """
    drv = str(drive_letter or "").strip().upper()[:1]
    if not drv or not ("A" <= drv <= "Z"):
        raise ValueError(f"Invalid drive letter: {drive_letter}")
    path = f"{drv}:\\"
    if not os.path.isdir(path):
        raise FileNotFoundError(f"Drive {path} does not exist")

    ctx = target_ctx or get_foreground_context()
    hwnd = int(ctx.get("hwnd") or 0)
    cls = str(ctx.get("class_name") or (get_window_class_name(hwnd) if hwnd else "")).lower()

    if hwnd and cls == "cabinetwclass":
        restore_window_focus(hwnd, allow_unminimize=False)
        press_hotkey("ctrl+l")
        time.sleep(0.08)
        press_hotkey("ctrl+a")
        time.sleep(0.02)
        type_text(path, press_enter=False)
        time.sleep(0.04)
        press_hotkey("enter")
        return f"Navigated Explorer in-place to {path}"

    if hwnd and cls == "#32770":
        restore_window_focus(hwnd, allow_unminimize=False)
        press_hotkey("alt+d")
        time.sleep(0.09)
        if not _is_focused_control_edit(hwnd):
            press_hotkey("alt+n")
            time.sleep(0.09)
        press_hotkey("ctrl+a")
        time.sleep(0.02)
        type_text(path, press_enter=False)
        time.sleep(0.04)
        press_hotkey("enter")
        return f"Navigated File Dialog in-place to {path}"

    os.startfile(path)
    return f"Opened {path}"


def move_active_window(direction: str = "up", amount_dp: int = 200, target_ctx: Optional[Dict[str, Any]] = None, target_app: str = "") -> str:
    """
    Deterministic 0-Token Window Positioning via Win32 SetWindowPos / ShowWindow:
      - direction: up | down | left | right | center | top | maximize | minimize
      - If target_app is named (e.g. '最大化浏览器'), resolves & focuses that window first.
      - If foreground is Desktop/Taskbar (hwnd == 0), falls back to the top-most visible user window!
      - Clamps cleanly inside the current monitor's work area (never flies off-screen!).
    """
    ctx = target_ctx or get_foreground_context()
    hwnd = int(ctx.get("hwnd") or 0)
    if target_app:
        kind, tgt = resolve_app_target(target_app, prefer_desktop=False)
        if kind == "window" and tgt and tgt.get("hwnd"):
            hwnd = int(tgt["hwnd"])
            restore_window_focus(hwnd, allow_unminimize=True)
    if not hwnd or not user32.IsWindow(hwnd):
        # Fallback: pick top-most visible (or any open for maximize) non-SnapCast user window
        wins = list_open_windows(limit=8)
        for w in wins:
            wh = int(w["hwnd"])
            if not user32.IsIconic(wh) or str(direction).lower() == "maximize":
                hwnd = wh
                restore_window_focus(hwnd, allow_unminimize=(str(direction).lower() == "maximize"))
                break
    if not hwnd or not user32.IsWindow(hwnd):
        raise ValueError("No active window to move")
    d = str(direction or "up").strip().lower()
    if d == "maximize":
        user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
        return "Maximized active window"
    if d == "minimize":
        user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        return "Minimized active window"
    # If maximized, restore first so SetWindowPos can move it
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    r = _RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        raise RuntimeError("Failed to read window rect")
    (wl, wt, wr, wb), scale = get_monitor_work_area_and_scale(hwnd)
    ww = max(120, int(r.right - r.left))
    wh = max(80, int(r.bottom - r.top))
    step = int(round(max(40, min(800, int(amount_dp))) * scale))
    nx, ny = int(r.left), int(r.top)
    if d == "up":
        ny = max(wt, ny - step)
    elif d == "down":
        ny = min(max(wt, wb - wh), ny + step)
    elif d == "left":
        nx = max(wl, nx - step)
    elif d == "right":
        nx = min(max(wl, wr - ww), nx + step)
    elif d == "center":
        nx = wl + max(0, (wr - wl - ww) // 2)
        ny = wt + max(0, (wb - wt - wh) // 2)
    elif d == "top":
        ny = wt + int(round(16 * scale))
    else:
        raise ValueError(f"Unsupported move direction: {direction}")
    SWP_NOSIZE = 0x0001
    SWP_NOZORDER = 0x0004
    user32.SetWindowPos(wintypes.HWND(hwnd), None, nx, ny, 0, 0, SWP_NOSIZE | SWP_NOZORDER)
    return f"Moved window {d} -> ({nx},{ny})"


def drag_rel(rx1: float, ry1: float, rx2: float, ry2: float, target_rect: Optional[List[int]] = None, steps: int = 12) -> str:
    """Smooth left-button drag from (rx1, ry1) to (rx2, ry2) in 0..1000 relative to target window."""
    for v in (rx1, ry1, rx2, ry2):
        if not (0.0 <= float(v) <= 1000.0):
            raise ValueError(f"drag_rel coordinate out of 0..1000: {v}")
    rect = target_rect if (target_rect and len(target_rect) == 4) else (get_foreground_context().get("rect") or [0, 0, 1920, 1080])
    l, t, r, b = rect
    x1 = int(l + (r - l) * (float(rx1) / 1000.0))
    y1 = int(t + (b - t) * (float(ry1) / 1000.0))
    x2 = int(l + (r - l) * (float(rx2) / 1000.0))
    y2 = int(t + (b - t) * (float(ry2) / 1000.0))
    user32.SetCursorPos(x1, y1)
    time.sleep(0.04)
    down_inp = _INPUT(type=INPUT_MOUSE)
    down_inp.u.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_LEFTDOWN, time=0, dwExtraInfo=0)
    user32.SendInput(1, ctypes.byref(down_inp), ctypes.sizeof(_INPUT))
    try:
        n = max(4, min(30, int(steps)))
        for i in range(1, n + 1):
            if _ABORT_EVENT.is_set():
                raise InterruptedError("Drag aborted by user")
            ix = int(x1 + (x2 - x1) * (i / float(n)))
            iy = int(y1 + (y2 - y1) * (i / float(n)))
            user32.SetCursorPos(ix, iy)
            time.sleep(0.015)
    finally:
        up_inp = _INPUT(type=INPUT_MOUSE)
        up_inp.u.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_LEFTUP, time=0, dwExtraInfo=0)
        user32.SendInput(1, ctypes.byref(up_inp), ctypes.sizeof(_INPUT))
    return f"Dragged ({int(rx1)},{int(ry1)}) -> ({int(rx2)},{int(ry2)})"


def execute_step(step: Dict[str, Any], dry_run: bool = False, target_ctx: Optional[Dict[str, Any]] = None) -> str:
    """Execute one compiled deterministic OS action step safely."""
    if _ABORT_EVENT.is_set():
        raise InterruptedError("Execution aborted by user (Esc x2)")
    kind = str(step.get("kind") or "").lower()
    args = step.get("args") if isinstance(step.get("args"), dict) else {}
    rect = (target_ctx or {}).get("rect")
    if PREVIEW_MODE == "mark" and kind != "click_rel":
        dry_run = True  # mark-only preview: nothing is executed except drawing the click target

    if dry_run:
        # Validate step arguments even in dry_run!
        if kind == "hotkey":
            parse_hotkey_combo(str(args.get("combo") or ""))
        elif kind == "open_drive":
            drv = str(args.get("drive") or "").strip().upper()[:1]
            if not ("A" <= drv <= "Z"):
                raise ValueError(f"Invalid drive: {drv}")
        elif kind == "click_rel":
            rx_f = float(args.get("rx", -1))
            ry_f = float(args.get("ry", -1))
            if not (0.0 <= rx_f <= 1000.0 and 0.0 <= ry_f <= 1000.0):
                raise ValueError(f"click_rel out of 0..1000: ({rx_f}, {ry_f})")
        elif kind == "drag_rel":
            for k in ("rx1", "ry1", "rx2", "ry2"):
                v = float(args.get(k, -1))
                if not (0.0 <= v <= 1000.0):
                    raise ValueError(f"drag_rel {k} out of 0..1000: {v}")
        elif kind == "move_window":
            d = str(args.get("direction") or "up").lower()
            if d not in ("up", "down", "left", "right", "center", "top", "maximize", "minimize"):
                raise ValueError(f"Unsupported move_window direction: {d}")
        elif kind not in ("click", "scroll", "type", "launch", "focus", "wait"):
            raise ValueError(f"Unsupported step kind: {kind}")
        return f"[DRY-RUN] {kind}({args})"

    with _ACTION_LOCK:
        if kind == "hotkey":
            return press_hotkey(str(args.get("combo") or ""))
        if kind == "click":
            return click_at_cursor(
                str(args.get("button") or "left"),
                bool(args.get("double", False)),
                region=str(args.get("region") or "cursor"),
                target_rect=rect,
            )
        if kind == "click_rel":
            return click_rel(
                float(args.get("rx", 500)),
                float(args.get("ry", 500)),
                button=str(args.get("button") or "left"),
                double=bool(args.get("double", False)),
                target_rect=rect,
            )
        if kind == "scroll":
            return scroll_at_cursor(
                int(args.get("amount", -360)),
                region=str(args.get("region") or "cursor"),
                target_rect=rect,
            )
        if kind == "type":
            return type_text(str(args.get("text") or ""), press_enter=bool(args.get("enter", False)))
        if kind == "launch":
            return launch_app(str(args.get("app") or ""), prefer_desktop=bool(args.get("prefer_desktop", False)))
        if kind == "focus":
            return focus_window_by_keyword(str(args.get("keyword") or ""))
        if kind == "open_drive":
            return open_drive(str(args.get("drive") or ""), target_ctx=target_ctx)
        if kind == "move_window":
            return move_active_window(
                direction=str(args.get("direction") or "up"),
                amount_dp=int(args.get("amount_dp", 200)),
                target_ctx=target_ctx,
                target_app=str(args.get("target_app") or ""),
            )
        if kind == "drag_rel":
            return drag_rel(
                float(args.get("rx1", 500)),
                float(args.get("ry1", 500)),
                float(args.get("rx2", 500)),
                float(args.get("ry2", 500)),
                target_rect=rect,
            )
        if kind == "wait":
            ms = max(20, min(3000, int(args.get("ms", 150))))
            time.sleep(ms / 1000.0)
            return f"Waited {ms}ms"
        raise ValueError(f"Unsupported step kind: {kind}")
