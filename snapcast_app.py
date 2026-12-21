# -*- coding: utf-8 -*-
"""
SnapCast — Zero-Token OS & GUI Action Compiler for Windows
===========================================================
Launches a frameless always-on-top Dynamic Island at top-center of the screen
that expands into a full control console on demand.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional
from urllib.parse import urlparse

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from core import skill_compiler, transcriber, win_driver, win_ocr

HOST = "127.0.0.1"
PORT = int(os.environ.get("SNAPCAST_PORT", "8765"))
SESSION_TOKEN = secrets.token_urlsafe(24)
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
ALLOWED_ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}
ALLOWED_AUDIO_EXTS = {".wav", ".webm", ".ogg", ".mp3", ".m4a"}
MAX_JSON_BYTES = 256 * 1024
MAX_AUDIO_BYTES = 10 * 1024 * 1024

_WINDOW_REF: Optional[Any] = None
_MODE_LOCK = threading.Lock()
_MODE_GEN = 0
_PILL_TIMERS: list[threading.Timer] = []
ISLAND_W, ISLAND_H = 216, 36
PANEL_W, PANEL_H = 920, 680


def _centered_logical_pos(w_log: int, top_margin_log: int = 24) -> tuple[int, int]:
    """Compute exact top-center logical (DIP) coordinates for pywebview at ANY DPI scaling (100%-250%+)."""
    (wl, wt, wr, _wb), scale = win_driver.get_monitor_work_area_and_scale(0)
    work_w_log = (wr - wl) / scale
    x_log = int(round((wl / scale) + max(0.0, (work_w_log - w_log) / 2.0)))
    y_log = int(round((wt / scale) + top_margin_log))
    return x_log, y_log


def _target_tracker_loop() -> None:
    """Continuously track the last non-SnapCast foreground window so UI clicks never steal focus."""
    while True:
        try:
            win_driver.poll_foreground_target()
        except Exception:
            pass
        time.sleep(0.30)


def _set_window_mode(mode: str, width: Optional[int] = None) -> bool:
    global _MODE_GEN
    win = _WINDOW_REF
    if win is None:
        return False
    try:
        if mode == "minimize":
            win.minimize()
            return True
        with _MODE_LOCK:
            _MODE_GEN += 1
            my_gen = _MODE_GEN
            for t in _PILL_TIMERS:
                try:
                    t.cancel()
                except Exception:
                    pass
            _PILL_TIMERS.clear()
        if mode == "maximize":
            win_driver.set_exclude_from_capture(False)
            win_driver.set_window_pill_region(False)
            hw = win_driver.find_own_window_hwnd()
            if hw:
                win_driver.user32.SetWindowPos(hw, win_driver.wintypes.HWND(-2), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
                win_driver.user32.ShowWindow(hw, 3)
                return True
            return False
        if mode == "panel":
            win_driver.set_exclude_from_capture(False)
            win_driver.set_window_pill_region(False)
            hw0 = win_driver.find_own_window_hwnd()
            if hw0 and win_driver.user32.IsZoomed(hw0):
                win_driver.user32.ShowWindow(hw0, 9)
            # Console panel is a normal window (NOT always-on-top) so other apps can be raised above it; the island stays on top.
            if not win_driver.position_own_window(PANEL_W, PANEL_H, top_margin_log=24, topmost=False):
                win.resize(PANEL_W, PANEL_H)
        else:
            try:
                w = max(ISLAND_W, min(520, int(width))) if width else ISLAND_W
            except (TypeError, ValueError):
                w = ISLAND_W
            if not win_driver.position_own_window(w, ISLAND_H, top_margin_log=10, topmost=True):
                win.resize(w, ISLAND_H)
            win_driver.set_exclude_from_capture(True)
            # Clip actual physical Win32 HWND into a razor-sharp pill immediately + guarded reapply
            win_driver.set_window_pill_region(True)

            def _guarded_pill():
                with _MODE_LOCK:
                    if _MODE_GEN != my_gen:
                        return
                win_driver.set_window_pill_region(True)

            t1 = threading.Timer(0.12, _guarded_pill)
            t1.daemon = True
            with _MODE_LOCK:
                if _MODE_GEN == my_gen:
                    _PILL_TIMERS.append(t1)
                    t1.start()
        return True
    except Exception:
        return False


class SnapCastHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _send_json(self, obj, code: int = 200):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _validate_request_security(self, require_token: bool = False, require_json_ct: bool = False) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        if host and host not in ALLOWED_HOSTS:
            self._send_json({"ok": False, "error": "Forbidden Host header"}, 403)
            return False
        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin and origin not in ALLOWED_ORIGINS:
            self._send_json({"ok": False, "error": "Forbidden Origin"}, 403)
            return False
        if require_token:
            tok = (self.headers.get("X-SnapCast-Token") or "").strip()
            if not secrets.compare_digest(tok, SESSION_TOKEN):
                self._send_json({"ok": False, "error": "Invalid or missing session token"}, 403)
                return False
        if require_json_ct:
            ct = (self.headers.get("Content-Type") or "").lower()
            if "application/json" not in ct:
                self._send_json({"ok": False, "error": "Content-Type must be application/json"}, 415)
                return False
        return True

    def _read_bounded_body(self, max_bytes: int) -> Optional[bytes]:
        raw_len = (self.headers.get("Content-Length") or "0").strip()
        try:
            length = int(raw_len)
        except ValueError:
            self._send_json({"ok": False, "error": "Invalid Content-Length"}, 400)
            return None
        if length < 0 or length > max_bytes:
            self._send_json({"ok": False, "error": f"Payload too large (max {max_bytes} bytes)"}, 413)
            return None
        return self.rfile.read(length) if length > 0 else b""

    def do_GET(self):
        try:
            if not self._validate_request_security(require_token=False):
                return
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                ui_path = os.path.join(ROOT_DIR, "ui.html")
                with open(ui_path, "r", encoding="utf-8") as fp:
                    html = fp.read().replace("__SNAPCAST_TOKEN__", SESSION_TOKEN)
                raw = html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            if path == "/api/state":
                cfg = skill_compiler.load_config()
                key = cfg.get("api_key", "")
                masked = (key[:4] + "***" + key[-4:]) if len(key) > 10 else ("***" if key else "")
                self._send_json({
                    "ok": True,
                    "skills": skill_compiler.load_skills(),
                    "stats": skill_compiler.load_stats(),
                    "context": win_driver.get_foreground_context(),
                    "config": {
                        "api_key_masked": masked,
                        "has_key": bool(key),
                        "base_url": cfg.get("base_url", ""),
                        "model": cfg.get("model", ""),
                    },
                })
                return
            self._send_json({"ok": False, "error": "Not found"}, 404)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, 500)

    def do_POST(self):
        try:
            path = urlparse(self.path).path
            if path == "/api/transcribe":
                if not self._validate_request_security(require_token=True, require_json_ct=False):
                    return
                body = self._read_bounded_body(MAX_AUDIO_BYTES)
                if body is None:
                    return
                ext = (self.headers.get("X-Audio-Ext") or ".wav").strip().lower()
                if ext not in ALLOWED_AUDIO_EXTS:
                    ext = ".wav"
                res = transcriber.transcribe_audio_bytes(body, suffix=ext, lang_hint="")
                self._send_json(res)
                return

            if not self._validate_request_security(require_token=True, require_json_ct=True):
                return
            body = self._read_bounded_body(MAX_JSON_BYTES)
            if body is None:
                return
            try:
                payload = json.loads(body.decode("utf-8") or "{}")
                if not isinstance(payload, dict):
                    payload = {}
            except Exception:
                self._send_json({"ok": False, "error": "Malformed JSON body"}, 400)
                return

            if path == "/api/run":
                from core import win_driver as _wd
                _pv = str(payload.get("preview") or "off")
                _dry = bool(payload.get("dry_run", False))
                if _pv in ("show", "mark") and _dry:
                    _pv = "mark"  # Dry-Run + Preview => mark-only; real target lookup is still needed to draw the ring
                if _pv == "mark":
                    _dry = False  # mark mode already executes nothing; dry_run would skip OCR/VLM target lookup
                _wd.set_preview_mode(_pv)
                try:
                    res = skill_compiler.run_command(
                        utterance=str(payload.get("text") or ""),
                        dry_run=_dry,
                        use_crop_vision=bool(payload.get("use_crop_vision", False)),
                        confirmed=bool(payload.get("confirmed", False)),
                    )
                finally:
                    _wd.set_preview_mode("off")
                self._send_json(res)
                return

            if path == "/api/window/mode":
                raw_mode = str(payload.get("mode") or "")
                mode = raw_mode if raw_mode in ("panel", "island", "minimize", "maximize") else "island"
                ok = _set_window_mode(mode, width=payload.get("w"))
                self._send_json({"ok": True, "mode": mode, "resized": ok})
                return

            if path == "/api/window/drag_delta":
                ok = win_driver.move_own_window_by(float(payload.get("dx", 0)), float(payload.get("dy", 0)))
                self._send_json({"ok": ok})
                return

            if path == "/api/window/close":
                self._send_json({"ok": True})
                threading.Timer(0.1, lambda: os._exit(0)).start()
                return

            if path == "/api/abort":
                win_driver.trigger_abort()
                self._send_json({"ok": True, "aborted": True})
                return

            if path == "/api/config":
                cfg = skill_compiler.save_config(
                    api_key=payload.get("api_key"),
                    base_url=payload.get("base_url"),
                    model=payload.get("model"),
                )
                self._send_json({"ok": True, "model": cfg["model"], "base_url": cfg["base_url"]})
                return

            if path == "/api/skills/delete":
                sid = str(payload.get("id") or "")
                skills = skill_compiler.delete_skill_by_id(sid)
                self._send_json({"ok": True, "skills": skills})
                return

            if path == "/api/skills/reset":
                skills = skill_compiler.reset_skills_to_seed()
                self._send_json({"ok": True, "skills": skills})
                return

            self._send_json({"ok": False, "error": "Not found"}, 404)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, 500)


def main():
    global _WINDOW_REF
    # Give SnapCast its own Windows Taskbar AppUserModelID (never inherits pythonw/other app icons!)
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SnapCast.Desktop.App")
    except Exception:
        pass

    threading.Thread(target=_target_tracker_loop, daemon=True).start()

    server = ThreadingHTTPServer((HOST, PORT), SnapCastHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"SnapCast running at http://{HOST}:{PORT}")

    transcriber.prewarm_async(1.0)
    win_ocr.prewarm_async(0.4)

    ico_path = os.path.join(ROOT_DIR, "assets", "snapcast.ico")

    def _on_started():
        win_driver.start_global_escape_watcher()
        for delay in (0.15, 0.5, 1.2):
            time.sleep(delay)
            if win_driver.apply_own_window_icon(ico_path):
                break

    class _JsApi:
        def drag_delta(self, dx: float, dy: float) -> bool:
            return win_driver.move_own_window_by(dx, dy)

    try:
        import webview
        x, y = _centered_logical_pos(PANEL_W, top_margin_log=24)
        print(f"Opening SnapCast Console at logical x={x}, y={y} ({PANEL_W}x{PANEL_H})")
        _WINDOW_REF = webview.create_window(
            "SnapCast",
            f"http://{HOST}:{PORT}",
            js_api=_JsApi(),
            width=PANEL_W,
            height=PANEL_H,
            min_size=(200, 36),
            x=x,
            y=y,
            frameless=True,
            easy_drag=False,
            on_top=True,
            resizable=False,
        )
        webview.start(func=_on_started, gui="edgechromium")
    except Exception as e:
        print(f"pywebview fallback ({e}); opening http://{HOST}:{PORT} in your browser...")
        try:
            import webbrowser
            webbrowser.open(f"http://{HOST}:{PORT}")
        except Exception:
            pass
        try:
            while True:
                threading.Event().wait(1)
        except KeyboardInterrupt:
            pass
    finally:
        try:
            server.shutdown()
        except Exception:
            pass
        os._exit(0)


if __name__ == "__main__":
    main()
