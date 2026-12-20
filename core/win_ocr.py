# -*- coding: utf-8 -*-
"""
SnapCast — Zero-Dependency Windows Native OCR Grounding Engine
===============================================================
Uses Windows 10/11 built-in WinRT `Windows.Media.Ocr` (read-only OS API,
same engine as Windows Snipping Tool / PowerToys Text Extractor):
  - Zero extra pip packages, zero model downloads, 100% offline & 0 Tokens!
  - Persistent warm background PowerShell WinRT worker (~100-200ms per scan)
  - Groups nearby OCR words into discrete UI button/label boxes so side-by-side
    buttons (e.g. [Btn A] [Btn B]) each get their own exact center (x, y)!
"""

from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

_NORM_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")

# Persistent PowerShell WinRT OCR worker script (UTF-8 stdin -> JSON stdout per line)
_PS_WORKER = r"""
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$ocr = $null
foreach ($tag in @('zh-Hans-CN', 'zh-CN', 'en-US')) {
    try {
        $lang = New-Object Windows.Globalization.Language($tag)
        if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) {
            $ocr = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
            if ($null -ne $ocr) { break }
        }
    } catch {}
}
if ($null -eq $ocr) {
    $ocr = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
[Console]::Out.WriteLine("READY")
[Console]::Out.Flush()

while ($true) {
    $path = [Console]::In.ReadLine()
    if ($null -eq $path) { break }
    $path = $path.Trim()
    if (-not $path) { continue }
    try {
        $fs = [System.IO.File]::OpenRead($path)
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bmp = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $res = Await ($ocr.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
        $w = $bmp.PixelWidth
        $h = $bmp.PixelHeight
        $items = New-Object System.Collections.ArrayList
        foreach ($line in $res.Lines) {
            $words = $line.Words
            if ($words.Count -eq 0) { continue }
            # Cluster adjacent words separated by small gaps into discrete UI labels/buttons
            $curText = ""
            $x0 = 999999.0; $y0 = 999999.0; $x1 = 0.0; $y1 = 0.0
            $prevRight = -1.0
            foreach ($wd in $words) {
                $r = $wd.BoundingRect
                $gap = if ($prevRight -ge 0) { $r.X - $prevRight } else { 0.0 }
                $thresh = [Math]::Max(18.0, $r.Height * 1.4)
                if ($prevRight -ge 0 -and $gap -gt $thresh -and $curText.Length -gt 0) {
                    $null = $items.Add(@{
                        text = $curText.Trim()
                        x = [int](($x0 + $x1) / 2.0)
                        y = [int](($y0 + $y1) / 2.0)
                        w = [int]($x1 - $x0)
                        h = [int]($y1 - $y0)
                    })
                    $curText = ""
                    $x0 = 999999.0; $y0 = 999999.0; $x1 = 0.0; $y1 = 0.0
                }
                if ($curText.Length -gt 0 -and $wd.Text -match '^[A-Za-z0-9]') { $curText += " " }
                $curText += $wd.Text
                if ($r.X -lt $x0) { $x0 = $r.X }
                if ($r.Y -lt $y0) { $y0 = $r.Y }
                if (($r.X + $r.Width) -gt $x1) { $x1 = $r.X + $r.Width }
                if (($r.Y + $r.Height) -gt $y1) { $y1 = $r.Y + $r.Height }
                $prevRight = $r.X + $r.Width
            }
            if ($curText.Length -gt 0) {
                $null = $items.Add(@{
                    text = $curText.Trim()
                    x = [int](($x0 + $x1) / 2.0)
                    y = [int](($y0 + $y1) / 2.0)
                    w = [int]($x1 - $x0)
                    h = [int]($y1 - $y0)
                })
            }
        }
        $stream.Dispose()
        $fs.Dispose()
        $out = @{ ok = $true; width = $w; height = $h; items = $items } | ConvertTo-Json -Depth 4 -Compress
        [Console]::Out.WriteLine($out)
    } catch {
        $msg = $_.Exception.Message
        if ($null -ne $_.Exception.InnerException) { $msg += " | " + $_.Exception.InnerException.Message }
        $err = @{ ok = $false; error = $msg } | ConvertTo-Json -Compress
        [Console]::Out.WriteLine($err)
    }
    [Console]::Out.Flush()
}
"""

_WORKER_LOCK = threading.Lock()
_PROC: Optional[subprocess.Popen] = None
_WORKER_SCRIPT_PATH: Optional[str] = None


def _ensure_worker() -> Optional[subprocess.Popen]:
    global _PROC, _WORKER_SCRIPT_PATH
    if _PROC is not None and _PROC.poll() is None:
        return _PROC
    try:
        if not _WORKER_SCRIPT_PATH or not os.path.isfile(_WORKER_SCRIPT_PATH):
            fd, path = tempfile.mkstemp(prefix="snapcast_ocr_", suffix=".ps1")
            with os.fdopen(fd, "w", encoding="utf-8-sig") as fp:
                fp.write(_PS_WORKER)
            _WORKER_SCRIPT_PATH = path
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", _WORKER_SCRIPT_PATH],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=flags,
        )
        ready = proc.stdout.readline().strip() if proc.stdout else ""
        if ready == "READY":
            _PROC = proc
            return _PROC
        proc.kill()
        return None
    except Exception:
        return None


def prewarm_async(delay_sec: float = 0.5) -> None:
    def _run():
        if delay_sec > 0:
            time.sleep(delay_sec)
        with _WORKER_LOCK:
            _ensure_worker()
    threading.Thread(target=_run, daemon=True).start()


def ocr_image_file(img_path: str) -> Dict[str, Any]:
    """Run Windows Native OCR on an image file and return discrete UI text boxes."""
    if not img_path or not os.path.isfile(img_path):
        return {"ok": False, "error": "Image file not found", "items": []}
    with _WORKER_LOCK:
        proc = _ensure_worker()
        if proc is None or proc.stdin is None or proc.stdout is None:
            return {"ok": False, "error": "Windows OCR worker unavailable", "items": []}
        try:
            proc.stdin.write(os.path.abspath(img_path) + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            if not line:
                return {"ok": False, "error": "Empty OCR response", "items": []}
            return json.loads(line)
        except Exception as e:
            try:
                proc.kill()
            except Exception:
                pass
            return {"ok": False, "error": str(e), "items": []}


def _norm(s: str) -> str:
    return _NORM_RE.sub("", str(s or "").lower())


def find_best_text_box(
    items: List[Dict[str, Any]],
    query: str,
    min_score: float = 0.72,
    img_w: int = 0,
    img_h: int = 0,
) -> Optional[Tuple[Dict[str, Any], float]]:
    """
    UI-Role Prior OCR Matcher (Innovation #2):
      - Strict alphanumeric token protection ('App-Pro' never collides with 'App' or 'AppAI')
      - Prefers real UI controls (short isolated labels in toolbar/sidebar/bottom-bar zones)
        over long body/chat paragraphs in the center of the window!
    """
    q = _norm(query)
    if len(q) < 2 or not items:
        return None
    q_alnum = re.findall(r"[a-z0-9]+", q)
    q_alnum_str = "".join(q_alnum)
    best_item: Optional[Dict[str, Any]] = None
    best_rank = 0.0
    best_raw_sc = 0.0
    _MNEMONIC_OR_BADGE_RE = re.compile(r"[\(（]\s*(?:[A-Za-z]|\d+)\s*[\)）]")
    for it in items:
        raw_text = str(it.get("text", ""))
        cleaned_raw = _MNEMONIC_OR_BADGE_RE.sub("", raw_text).strip() or raw_text
        t = _norm(cleaned_raw)
        if len(t) < 2:
            continue
        t_alnum = re.findall(r"[a-z0-9]+", t)
        t_alnum_str = "".join(t_alnum)
        # Strict ordered alphanumeric protection (handles both sides, prevents 'Mode3D' -> 'Mode' & 'App-Pro' -> 'App')
        if q_alnum_str or t_alnum_str:
            if q_alnum_str != t_alnum_str:
                if not q_alnum_str or not t_alnum_str:
                    continue
                if len(q_alnum_str) <= 4 or len(t_alnum_str) <= 4:
                    continue
                if difflib.SequenceMatcher(None, q_alnum_str, t_alnum_str).ratio() < 0.85:
                    continue
        if q == t:
            sc = 1.0
        elif q in t:
            cov = len(q) / float(len(t))
            # Reject long body/chat paragraphs containing a short query word!
            if cov < 0.40 or len(t) > max(12, int(len(q) * 2.5)):
                continue
            sc = 0.55 + 0.42 * cov
        elif t in q and len(t) >= 3 and (len(t) / len(q)) >= 0.70:
            sc = 0.74 + 0.10 * (len(t) / len(q))
        else:
            seq = difflib.SequenceMatcher(None, q, t).ratio()
            overlap = len(set(q) & set(t)) / max(1, len(set(q)))
            sc = 0.65 * seq + 0.35 * overlap
            len_ratio = min(len(q), len(t)) / max(len(q), len(t))
            if len_ratio < 0.55:
                sc *= 0.70
        # UI-Role prior adjustment (buttons/tabs/sidebars beat long body/chat text & window title bars!)
        ui_bonus = 0.0
        if len(t) <= 10:
            ui_bonus += 0.04
        elif len(t) >= 14:
            ui_bonus -= 0.16
        if img_w > 0 and img_h > 0:
            ix = float(it.get("x", img_w / 2))
            iy = float(it.get("y", img_h / 2))
            nx = ix / float(img_w)
            ny = iy / float(img_h)
            is_title_bar = (ny < 0.055) or (iy < 34.0)
            in_bottom_bar = (ny > 0.84)
            in_chrome_zone = (ny < 0.14) or in_bottom_bar or (nx < 0.24) or (nx > 0.76)
            if is_title_bar:
                ui_bonus -= 0.25
            elif in_bottom_bar and len(t) <= 12:
                ui_bonus += 0.07
            elif in_chrome_zone and len(t) <= 12:
                ui_bonus += 0.05
            elif (not in_chrome_zone) and len(t) >= 12:
                ui_bonus -= 0.06
        rank_sc = sc + ui_bonus
        if rank_sc > best_rank:
            best_rank = rank_sc
            best_raw_sc = sc
            best_item = it
    eff_min = min_score if q_alnum_str else min(min_score, 0.68)
    if best_item is not None and best_raw_sc >= eff_min and best_rank >= eff_min:
        return best_item, round(best_raw_sc, 3)
    return None


def find_ui_text_in_window(rect: List[int], query: str, exclude_rect: Optional[List[int]] = None) -> Optional[Dict[str, Any]]:
    """
    Capture the active target window at native lossless resolution, run Windows Native OCR,
    ignore any text inside SnapCast's own floating window (exclude_rect),
    and return normalized (rx, ry) in 0..1000 for the best matching UI text button.
    """
    if not rect or len(rect) != 4:
        return None
    l, t, r, b = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
    if r - l < 60 or b - t < 40:
        return None
    tmp_png = None
    try:
        from PIL import ImageGrab, ImageOps, ImageStat
        img = ImageGrab.grab(bbox=(l, t, r, b), all_screens=True).convert("RGB")
        # Auto-invert dark-mode UIs so Windows OCR reads crisp dark-on-white glyphs!
        luma = ImageStat.Stat(img.convert("L")).mean[0]
        if luma < 110:
            img = ImageOps.autocontrast(ImageOps.invert(img))
        fd, tmp_png = tempfile.mkstemp(prefix="snapcast_win_", suffix=".png")
        os.close(fd)
        img.save(tmp_png, format="PNG")
        res = ocr_image_file(tmp_png)
        if not res.get("ok") or not res.get("items"):
            return None
        items = res["items"]
        # Filter out any OCR boxes falling inside SnapCast's own floating Dynamic Island!
        if exclude_rect and len(exclude_rect) == 4:
            el, et, er, eb = [int(v) for v in exclude_rect]
            # Convert exclude_rect from screen coords to target-window-local pixel coords (with 8px margin)
            xl0, yt0, xl1, yb1 = el - l - 8, et - t - 8, er - l + 8, eb - t + 8
            items = [it for it in items if not (xl0 <= it.get("x", -999) <= xl1 and yt0 <= it.get("y", -999) <= yb1)]
        w = max(1, int(res.get("width") or img.width))
        h = max(1, int(res.get("height") or img.height))
        hit = find_best_text_box(items, query, img_w=w, img_h=h)
        if not hit:
            return None
        box, score = hit
        rx = round(max(0.0, min(1000.0, (box["x"] / float(w)) * 1000.0)), 1)
        ry = round(max(0.0, min(1000.0, (box["y"] / float(h)) * 1000.0)), 1)
        return {"rx": rx, "ry": ry, "matched_text": box["text"], "score": score}
    except Exception:
        return None
    finally:
        if tmp_png and os.path.isfile(tmp_png):
            try:
                os.remove(tmp_png)
            except Exception:
                pass
