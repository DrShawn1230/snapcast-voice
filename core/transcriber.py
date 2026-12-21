# -*- coding: utf-8 -*-
"""
SnapCast — Self-Contained Local Offline Voice Transcriber
==========================================================
Uses faster-whisper locally (zero cloud audio upload, zero external repo dependency).
Configure model size via SNAPCAST_WHISPER_MODEL env var (default: 'base').
"""

from __future__ import annotations

import ctypes
import io
import os
import re
import threading
from typing import Any, Dict, Optional

_LCMAP_SIMPLIFIED_CHINESE = 0x02000000

_WHISPER_HALLUCINATIONS = {
    "you", "bye", "so far", "thank you", "thanks",
    "thanks for watching", "thank you for watching",
    "subtitles", "subtitle", "mbc", "amara",
    "谢谢观看", "感谢观看", "字幕", "请不吝点赞", "订阅频道",
}
_PUNCT_STRIP_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)


def _is_hallucination(text: str) -> bool:
    if not text:
        return True
    cleaned = _PUNCT_STRIP_RE.sub(" ", text.lower()).strip()
    return (not cleaned) or (cleaned in _WHISPER_HALLUCINATIONS)


def _to_simplified_zh(text: str) -> str:
    """Convert any Traditional Chinese characters to Simplified Chinese via native Windows kernel32 (<0.05ms, 0 deps)."""
    if not text:
        return ""
    try:
        k32 = ctypes.windll.kernel32
        n = k32.LCMapStringEx("zh-CN", _LCMAP_SIMPLIFIED_CHINESE, text, len(text), None, 0, None, None, 0)
        if n > 0:
            buf = ctypes.create_unicode_buffer(n + 1)
            if k32.LCMapStringEx("zh-CN", _LCMAP_SIMPLIFIED_CHINESE, text, len(text), buf, n, None, None, 0) > 0:
                return buf.value
    except Exception:
        pass
    return text

_MODEL_LOCK = threading.Lock()
_MODEL: Any = None
_MODEL_ERR: Optional[str] = None


def _get_model():
    global _MODEL, _MODEL_ERR
    if _MODEL is not None:
        return _MODEL
    with _MODEL_LOCK:
        if _MODEL is not None:
            return _MODEL
        try:
            os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
            try:
                from huggingface_hub import file_download as _hf_fd
                _hf_fd.are_symlinks_supported = lambda *a, **k: False
            except Exception:
                pass
            try:
                import torch
                torch_lib = os.path.join(os.path.dirname(torch.__file__), "lib")
                if os.path.isdir(torch_lib):
                    if hasattr(os, "add_dll_directory"):
                        os.add_dll_directory(torch_lib)
                    os.environ["PATH"] = torch_lib + os.pathsep + os.environ.get("PATH", "")
            except Exception:
                pass
            from faster_whisper import WhisperModel
            env_size = os.environ.get("SNAPCAST_WHISPER_MODEL", "").strip()
            device = os.environ.get("SNAPCAST_WHISPER_DEVICE", "auto").strip() or "auto"
            if device == "auto":
                try:
                    import ctranslate2
                    if ctranslate2.get_cuda_device_count() > 0:
                        gpu_size = env_size or "large-v3-turbo"
                        _MODEL = WhisperModel(gpu_size, device="cuda", compute_type="int8_float16")
                        _MODEL_ERR = None
                        return _MODEL
                except Exception:
                    pass
                cpu_size = env_size or "small"
                _MODEL = WhisperModel(cpu_size, device="cpu", compute_type="int8")
            else:
                compute = "int8" if device == "cpu" else "int8_float16"
                chosen_size = env_size or ("small" if device == "cpu" else "large-v3-turbo")
                _MODEL = WhisperModel(chosen_size, device=device, compute_type=compute)
            _MODEL_ERR = None
            return _MODEL
        except Exception as e:
            _MODEL_ERR = str(e)
            return None


def prewarm_async(delay_sec: float = 1.0) -> None:
    def _run():
        if delay_sec > 0:
            threading.Event().wait(delay_sec)
        _get_model()
    threading.Thread(target=_run, daemon=True).start()


def transcribe_audio_bytes(audio_bytes: bytes, suffix: str = ".wav", lang_hint: str = "") -> Dict[str, Any]:
    if not audio_bytes or len(audio_bytes) < 200:
        return {"ok": False, "text": "", "error": "Audio too short"}
    model = _get_model()
    if model is None:
        return {
            "ok": False,
            "text": "",
            "error": f"Local speech model unavailable ({_MODEL_ERR or 'install faster-whisper'})",
        }
    try:
        lang = (lang_hint or os.environ.get("SNAPCAST_WHISPER_LANG", "auto")).strip()
        kw: Dict[str, Any] = {
            "beam_size": 2,
            "best_of": 1,
            "temperature": 0.0,
            "vad_filter": False,
            "without_timestamps": True,
            "condition_on_previous_text": False,
            "no_speech_threshold": 0.6,
            "compression_ratio_threshold": 2.2,
            "log_prob_threshold": -1.0,
            "initial_prompt": (
                "Windows 桌面语音控制指令。例如：打开浏览器，新建标签页，"
                "选择自定义范围，输入 2019 到 2023，搜索栏输入 Topology Optimization，"
                "往下滑，关闭窗口。"
            ),
        }
        if lang and lang.lower() != "auto":
            kw["language"] = lang
        segments, _info = model.transcribe(io.BytesIO(audio_bytes), **kw)
        kept = []
        for seg in segments:
            if getattr(seg, "no_speech_prob", 0.0) > 0.72:
                continue
            if getattr(seg, "avg_logprob", 0.0) < -1.15:
                continue
            kept.append(seg.text)
        text = "".join(kept).strip()
        text = _to_simplified_zh(text)
        if _is_hallucination(text):
            return {"ok": True, "text": ""}
        return {"ok": True, "text": text}
    except Exception as e:
        return {"ok": False, "text": "", "error": str(e)}
