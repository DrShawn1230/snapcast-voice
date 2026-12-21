# -*- coding: utf-8 -*-
"""
SnapCast V2 — Hardened Zero-Token Action Compiler
==================================================
Upgrades over V1:
  - Thread-safe atomic JSON persistence (RLock + .tmp + os.replace; never wipes on parse error)
  - Chatter / complaint / fragment gate (zero accidental execution or cache poisoning)
  - Parameterized 0-Token built-in skills (open any drive C:/D:/E:, region scroll left/right/center, launch/focus any app)
  - Hardened fuzzy matcher (negation guard, entity/direction guard, ASR homophone normalization)
  - Strict Safety Guard (returns requires_confirmation=True for destructive actions)
  - Rich open-window + target-app context injected into LLM compiler
  - Clipboard-sequence-verified Cursor Text Tool (never leaks stale clipboard passwords)
  - Never caches dry-run, failed, guarded, too-short, or too-long utterances
"""

from __future__ import annotations

import copy
import difflib
import json
import os
import re
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from core import win_driver, win_ocr

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILLS_PATH = os.path.join(ROOT_DIR, "skills", "compiled_skills.json")
STATS_PATH = os.path.join(ROOT_DIR, "skills", "stats.json")
HISTORY_PATH = os.path.join(ROOT_DIR, "skills", "history.jsonl")
CONFIG_PATH = os.path.join(ROOT_DIR, "config.json")

_STORE_LOCK = threading.RLock()
_NORM_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")
_ACTION_VERB_PREFIX_RE = re.compile(r"^(?:进入|返回|回到|切换到|切到|转到|点开|点击|打开|goto|switchto|click|open)+", re.IGNORECASE)

# ASR homophone normalizations for Chinese voice control
_ASR_FIXES: List[Tuple[str, str]] = [
    ("打開", "打开"), ("我們", "我们"), ("關閉", "关闭"), ("點擊", "点击"), ("標誌", "标志"), ("說", "说"),
    ("體積", "体积"), ("視窗", "窗口"), ("文件夾", "文件夹"), ("檔案", "文件"),
    ("瀏覽器", "浏览器"), ("關掉", "关掉"), ("對大話", "最大化"), ("对大话", "最大化"),
    ("对大化", "最大化"), ("對大化", "最大化"), ("新开一个网页", "新建标签页"),
    ("左邊藍", "左边栏"), ("左邊欄", "左边栏"), ("左欄", "左边栏"), ("左側欄", "左边栏"),
    ("右邊藍", "右边栏"), ("右邊欄", "右边栏"), ("右欄", "右边栏"), ("右側欄", "右边栏"),
    ("左边蓝", "左边栏"), ("左边篮", "左边栏"), ("左栏", "左边栏"), ("左侧栏", "左边栏"),
    ("右边蓝", "右边栏"), ("右边篮", "右边栏"), ("右栏", "右边栏"), ("右侧栏", "右边栏"),
    ("划块", "滑块"), ("好块", "滑块"), ("滑快", "滑块"), ("划一划", "滑一下"), ("活一活", "滑一下"),
    ("anti-gravity", "antigravity"), ("anti-gruity", "antigravity"), ("antigruity", "antigravity"),
    ("再次定义", "在自定义"), ("自定意", "自定义"), ("搜所", "搜索"), ("最小话", "最小化"),
]

_FILLER_PREFIX_RE = re.compile(r"^(?:请|麻烦|帮我|给我|能不能|可以|然后|接着|好了|先|再|把|我想|我要|我说|我们|你|现在|立刻|马上)+")
_FILLER_SUFFIX_RE = re.compile(r"(?:一下|一点|一会|看看|看一看|吧|呢|啊|呀|嘛|哦|了)+$")
_NEGATION_RE = re.compile(r"(?:不要|别|勿|停止执行|取消执行|don'?t|do not|never)", re.IGNORECASE)
_CHATTER_RE = re.compile(
    r"(?:我觉得|然后我跟|刚才|划错了|点错了|搞错了|按错了|你那是|不是我说|不是这个|不对|没反应|没打开|打不开|失败了|没成功|卡住了|等一下|别动|今天天气|吃什么|好累|不想干|明天再说|算了|无语|卧槽|我靠|为什么|怎么回事|搞什么|哈哈|谢谢|你好啊|在吗|never\s+mind|wait\s+a\s+second|thank\s+you|didn'?t\s+work|wrong\s+one)",
    re.IGNORECASE,
)
_BARE_STOPWORDS = {"打开", "关闭", "关掉", "点击", "开始", "那个", "这个", "什么", "你好", "好的", "可以", "嗯", "啊", "ok", "yes", "no", "open", "close", "you", "bye", "sofar", "thankyou", "thanks"}

# Built-in universal Windows seed skills (0 Token out of the box!)
_SEED_SKILLS: List[Dict[str, Any]] = [
    {"id": "seed_mute", "app": "*", "triggers": ["静音", "取消静音", "mute", "unmute", "toggle mute"], "label": "Toggle System Mute", "steps": [{"kind": "hotkey", "args": {"combo": "vol_mute"}}], "hits": 0, "source": "seed"},
    {"id": "seed_vol_up", "app": "*", "triggers": ["音量大一点", "调大音量", "声音大点", "volume up", "louder"], "label": "Volume Up", "steps": [{"kind": "hotkey", "args": {"combo": "vol_up"}}, {"kind": "hotkey", "args": {"combo": "vol_up"}}], "hits": 0, "source": "seed"},
    {"id": "seed_vol_down", "app": "*", "triggers": ["音量小一点", "调小音量", "声音小点", "volume down", "quieter"], "label": "Volume Down", "steps": [{"kind": "hotkey", "args": {"combo": "vol_down"}}, {"kind": "hotkey", "args": {"combo": "vol_down"}}], "hits": 0, "source": "seed"},
    {"id": "seed_desktop", "app": "*", "triggers": ["回到桌面", "返回桌面", "显示桌面", "show desktop", "minimize all"], "label": "Show Desktop", "steps": [{"kind": "hotkey", "args": {"combo": "win+d"}}], "hits": 0, "source": "seed"},
    {"id": "seed_switch", "app": "*", "triggers": ["切换窗口", "上一个窗口", "switch window", "alt tab"], "label": "Switch Window", "steps": [{"kind": "hotkey", "args": {"combo": "alt+tab"}}], "hits": 0, "source": "seed"},
    {"id": "seed_save", "app": "*", "triggers": ["保存", "保存文件", "save", "save file"], "label": "Save (Ctrl+S)", "steps": [{"kind": "hotkey", "args": {"combo": "ctrl+s"}}], "hits": 0, "source": "seed"},
    {"id": "seed_undo", "app": "*", "triggers": ["撤销", "撤回", "撤回去", "undo"], "label": "Undo (Ctrl+Z)", "steps": [{"kind": "hotkey", "args": {"combo": "ctrl+z"}}], "hits": 0, "source": "seed"},
    {"id": "seed_copy", "app": "*", "triggers": ["复制", "copy"], "label": "Copy (Ctrl+C)", "steps": [{"kind": "hotkey", "args": {"combo": "ctrl+c"}}], "hits": 0, "source": "seed"},
    {"id": "seed_paste", "app": "*", "triggers": ["粘贴", "paste"], "label": "Paste (Ctrl+V)", "steps": [{"kind": "hotkey", "args": {"combo": "ctrl+v"}}], "hits": 0, "source": "seed"},
    {"id": "seed_screenshot", "app": "*", "triggers": ["截屏", "截图", "screenshot", "snip"], "label": "Snipping Tool (Win+Shift+S)", "steps": [{"kind": "hotkey", "args": {"combo": "win+shift+s"}}], "hits": 0, "source": "seed"},
    {"id": "seed_scroll_down", "app": "*", "triggers": ["往下滑", "再往下滑", "往下滑一滑", "向下滚动", "scroll down"], "label": "Scroll Down", "steps": [{"kind": "scroll", "args": {"amount": -420, "region": "cursor"}}], "hits": 0, "source": "seed"},
    {"id": "seed_scroll_up", "app": "*", "triggers": ["往上滑", "再往上滑", "往上滑一滑", "向上滚动", "scroll up"], "label": "Scroll Up", "steps": [{"kind": "scroll", "args": {"amount": 420, "region": "cursor"}}], "hits": 0, "source": "seed"},
    {"id": "seed_scroll_bottom", "app": "*", "triggers": ["滑到底部", "滚到底部", "拉到底部", "scroll to bottom"], "label": "Scroll to Bottom (End)", "steps": [{"kind": "hotkey", "args": {"combo": "end"}}], "hits": 0, "source": "seed"},
    {"id": "seed_scroll_top", "app": "*", "triggers": ["回到顶部", "滑到顶部", "滚到顶部", "scroll to top"], "label": "Scroll to Top (Home)", "steps": [{"kind": "hotkey", "args": {"combo": "home"}}], "hits": 0, "source": "seed"},
    {"id": "seed_close_win", "app": "*", "triggers": ["关闭窗口", "关掉窗口", "关掉这个窗口", "关闭当前窗口", "close window"], "label": "Close Window (Alt+F4)", "steps": [{"kind": "hotkey", "args": {"combo": "alt+f4"}}], "hits": 0, "source": "seed"},
    {"id": "seed_notepad", "app": "*", "triggers": ["打开记事本", "open notepad"], "label": "Launch Notepad", "steps": [{"kind": "launch", "args": {"app": "notepad"}}], "hits": 0, "source": "seed"},
    {"id": "seed_calc", "app": "*", "triggers": ["打开计算器", "open calculator", "open calc"], "label": "Launch Calculator", "steps": [{"kind": "launch", "args": {"app": "calc"}}], "hits": 0, "source": "seed"},
    {"id": "seed_explorer", "app": "*", "triggers": ["打开文件管理器", "打开资源管理器", "打开我的电脑", "我的电脑", "open explorer", "open files", "open this pc"], "label": "Launch Explorer", "steps": [{"kind": "launch", "args": {"app": "explorer"}}], "hits": 0, "source": "seed"},
    {"id": "seed_browser", "app": "*", "triggers": ["打开浏览器", "open browser", "open edge"], "label": "Launch Browser", "steps": [{"kind": "launch", "args": {"app": "edge"}}], "hits": 0, "source": "seed"},
    {"id": "seed_zoom_in", "app": "*", "triggers": ["放大网页", "放大页面", "zoom in"], "label": "Zoom In (Ctrl++)", "steps": [{"kind": "hotkey", "args": {"combo": "ctrl++"}}], "hits": 0, "source": "seed"},
    {"id": "seed_zoom_out", "app": "*", "triggers": ["缩小网页", "缩小页面", "zoom out"], "label": "Zoom Out (Ctrl+-)", "steps": [{"kind": "hotkey", "args": {"combo": "ctrl+-"}}], "hits": 0, "source": "seed"},
    {"id": "seed_snap_left", "app": "*", "triggers": ["放左半屏", "左半屏", "窗口靠左", "snap left"], "label": "Snap Window Left (Win+Left)", "steps": [{"kind": "hotkey", "args": {"combo": "win+left"}}], "hits": 0, "source": "seed"},
    {"id": "seed_snap_right", "app": "*", "triggers": ["放右半屏", "右半屏", "窗口靠右", "snap right"], "label": "Snap Window Right (Win+Right)", "steps": [{"kind": "hotkey", "args": {"combo": "win+right"}}], "hits": 0, "source": "seed"},
    {"id": "seed_new_tab", "app": "*", "triggers": ["新建标签页", "新标签页", "新建页面", "新建网页", "新开页面", "新开网页", "新页面", "新建一个页面", "新建一个标签页", "打开新页面", "开个新标签", "new tab"], "label": "New Tab (Ctrl+T)", "steps": [{"kind": "hotkey", "args": {"combo": "ctrl+t"}}], "hits": 0, "source": "seed"},
    {"id": "seed_close_tab", "app": "*", "triggers": ["关闭标签页", "关闭当前页面", "关掉标签页", "close tab"], "label": "Close Tab (Ctrl+W)", "steps": [{"kind": "hotkey", "args": {"combo": "ctrl+w"}}], "hits": 0, "source": "seed"},
    {"id": "seed_refresh", "app": "*", "triggers": ["刷新页面", "刷新一下", "refresh page"], "label": "Refresh (F5)", "steps": [{"kind": "hotkey", "args": {"combo": "f5"}}], "hits": 0, "source": "seed"},
    {"id": "seed_explorer_up", "app": "explorer.exe", "triggers": ["返回上一级", "上一级目录", "上一层", "go up", "parent folder"], "label": "Up One Level (Alt+Up)", "steps": [{"kind": "hotkey", "args": {"combo": "alt+up"}}], "hits": 0, "source": "seed"},
    {"id": "seed_new_folder", "app": "explorer.exe", "triggers": ["新建文件夹", "创建文件夹", "new folder"], "label": "New Folder (Ctrl+Shift+N)", "steps": [{"kind": "hotkey", "args": {"combo": "ctrl+shift+n"}}], "hits": 0, "source": "seed"},
]


def _seed(sid: str, triggers: List[str], label: str, combos: List[str], app: str = "*") -> Dict[str, Any]:
    return {"id": sid, "app": app, "triggers": triggers, "label": label,
            "steps": [{"kind": "hotkey", "args": {"combo": c}} for c in combos], "hits": 0, "source": "seed"}


# Extra universal seeds: common browser / window / editing / Explorer / Office actions in EN + ZH.
_SEED_SKILLS += [
    _seed("seed_reopen_tab", ["恢复关闭的标签页", "重新打开标签页", "恢复刚才的页面", "reopen tab", "restore tab"], "Reopen Closed Tab (Ctrl+Shift+T)", ["ctrl+shift+t"]),
    _seed("seed_next_tab", ["下一个标签页", "下一个页面", "切到下一页", "next tab"], "Next Tab (Ctrl+Tab)", ["ctrl+tab"]),
    _seed("seed_prev_tab", ["上一个标签页", "上一个页面", "切到上一页", "previous tab", "prev tab"], "Previous Tab (Ctrl+Shift+Tab)", ["ctrl+shift+tab"]),
    _seed("seed_back", ["后退", "返回上一页", "回退", "go back", "back"], "Back (Alt+Left)", ["alt+left"]),
    _seed("seed_forward", ["前进", "下一页面", "go forward", "forward"], "Forward (Alt+Right)", ["alt+right"]),
    _seed("seed_addr_bar", ["地址栏", "选中地址栏", "定位地址栏", "focus address bar", "address bar"], "Focus Address Bar (Ctrl+L)", ["ctrl+l"]),
    _seed("seed_new_window", ["新建窗口", "新开窗口", "新窗口", "new window"], "New Window (Ctrl+N)", ["ctrl+n"]),
    _seed("seed_incognito", ["无痕模式", "无痕窗口", "隐私窗口", "incognito", "private window"], "Incognito Window (Ctrl+Shift+N)", ["ctrl+shift+n"], app="msedge.exe"),
    _seed("seed_find", ["查找", "搜索页面", "页面内搜索", "find", "search page"], "Find (Ctrl+F)", ["ctrl+f"]),
    _seed("seed_select_all", ["全选", "选中全部", "select all"], "Select All (Ctrl+A)", ["ctrl+a"]),
    _seed("seed_cut", ["剪切", "cut"], "Cut (Ctrl+X)", ["ctrl+x"]),
    _seed("seed_redo", ["重做", "恢复撤销", "redo"], "Redo (Ctrl+Y)", ["ctrl+y"]),
    _seed("seed_print", ["打印", "print"], "Print (Ctrl+P)", ["ctrl+p"]),
    _seed("seed_new_doc", ["新建文档", "新建文件", "new document", "new file"], "New (Ctrl+N)", ["ctrl+n"]),
    _seed("seed_fullscreen", ["全屏", "全屏显示", "退出全屏", "fullscreen", "full screen"], "Fullscreen (F11)", ["f11"]),
    _seed("seed_devtools", ["开发者工具", "打开控制台", "developer tools", "devtools"], "Developer Tools (F12)", ["f12"]),
    _seed("seed_hard_refresh", ["强制刷新", "彻底刷新", "hard refresh"], "Hard Refresh (Ctrl+F5)", ["ctrl+f5"]),
    _seed("seed_page_down", ["下一屏", "往下翻页", "翻到下一页", "page down"], "Page Down", ["pgdn"]),
    _seed("seed_page_up", ["上一屏", "往上翻页", "翻到上一页", "page up"], "Page Up", ["pgup"]),
    _seed("seed_escape", ["取消", "退出", "按退出键", "escape", "cancel"], "Escape", ["esc"]),
    _seed("seed_enter", ["确认", "回车", "按回车", "press enter", "confirm"], "Enter", ["enter"]),
    _seed("seed_maximize", ["最大化窗口", "窗口最大化", "maximize window", "maximize"], "Maximize (Win+Up)", ["win+up"]),
    _seed("seed_minimize", ["最小化窗口", "窗口最小化", "minimize window", "minimize"], "Minimize (Win+Down)", ["win+down"]),
    _seed("seed_task_view", ["任务视图", "所有窗口", "多任务", "task view"], "Task View (Win+Tab)", ["win+tab"]),
    _seed("seed_task_manager", ["任务管理器", "打开任务管理器", "task manager"], "Task Manager (Ctrl+Shift+Esc)", ["ctrl+shift+esc"]),
    _seed("seed_settings", ["打开设置", "系统设置", "windows设置", "open settings"], "Windows Settings (Win+I)", ["win+i"]),
    _seed("seed_explorer_win", ["打开此电脑窗口", "资源管理器窗口", "open file explorer"], "Open Explorer (Win+E)", ["win+e"]),
    _seed("seed_rename", ["重命名", "改名", "rename"], "Rename (F2)", ["f2"], app="explorer.exe"),
    _seed("seed_properties", ["属性", "查看属性", "properties"], "Properties (Alt+Enter)", ["alt+enter"], app="explorer.exe"),
    _seed("seed_ppt_start", ["开始放映", "从头放映", "幻灯片放映", "start slideshow"], "Start Slideshow (F5)", ["f5"], app="powerpnt.exe"),
    _seed("seed_ppt_next", ["下一页", "下一张", "下一张幻灯片", "next slide"], "Next Slide (Right)", ["right"], app="powerpnt.exe"),
    _seed("seed_ppt_prev", ["上一页", "上一张", "上一张幻灯片", "previous slide"], "Previous Slide (Left)", ["left"], app="powerpnt.exe"),
    _seed("seed_ppt_end", ["结束放映", "退出放映", "end slideshow"], "End Slideshow (Esc)", ["esc"], app="powerpnt.exe"),
    _seed("seed_media_play", ["播放", "暂停", "播放暂停", "play", "pause"], "Play / Pause", ["media_play"]),
    _seed("seed_media_next", ["下一首", "下一曲", "next track"], "Next Track", ["media_next"]),
    _seed("seed_media_prev", ["上一首", "上一曲", "previous track"], "Previous Track", ["media_prev"]),
]

# Canonical synonym folding (applied to both utterance and triggers) so different phrasings share one skill.
_SYNONYM_RULES: List[Tuple["re.Pattern[str]", str]] = [
    (re.compile(r"(?:新建|新开|新增|打开|开一个|开个|创建)(?:一个|个)?(?:新的)?(?:标签页|标签|页面|网页|tab)(?!页)"), "新建标签页"),
    (re.compile(r"(?:关闭|关掉|关了)(?:当前|这个|这一)?(?:标签页|标签|页面|网页)"), "关闭标签页"),
    (re.compile(r"(?:新建|新开|新增|打开)(?:一个|个)?(?:新的)?窗口"), "新建窗口"),
]


def _atomic_write_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, indent=2)
        fp.flush()
        os.fsync(fp.fileno())
    os.replace(tmp, path)


def _preprocess_utterance(s: str) -> str:
    txt = str(s or "").strip()
    low = txt.lower()
    for bad, good in _ASR_FIXES:
        low = low.replace(bad, good)
    low = low.strip()
    for pat, canon in _SYNONYM_RULES:
        if pat.fullmatch(re.sub(r"^(?:请|麻烦|帮我|给我|我想|我要|再|然后)+", "", re.sub(r"(?:一下|吧|呀|啊|吗)+$", "", low))):
            return canon
    return low


def _norm(s: str) -> str:
    t = _preprocess_utterance(s)
    t = _NORM_RE.sub("", t)
    t = _FILLER_PREFIX_RE.sub("", t)
    t = _FILLER_SUFFIX_RE.sub("", t)
    return t


def _norm_intent(s: str) -> str:
    """Canonicalize synonymous navigation/click verbs so '进入X'/'返回X'/'点击X' hit the same cached skill."""
    t = _norm(s)
    stripped = _ACTION_VERB_PREFIX_RE.sub("", t)
    return stripped if len(stripped) >= 2 else t


def is_non_command_chatter(utterance: str) -> Optional[str]:
    """Return reason string if utterance is conversational chatter/complaint/fragment, else None."""
    raw = str(utterance or "").strip()
    if not raw:
        return "Empty command"
    low = _preprocess_utterance(raw)
    norm_full = _NORM_RE.sub("", low)
    norm_stripped = _norm(raw)
    if len(norm_full) < 2 or norm_full in _BARE_STOPWORDS or len(norm_stripped) < 2 or norm_stripped in _BARE_STOPWORDS:
        return f"Ignored too-short/generic fragment '{raw}'"
    if _CHATTER_RE.search(low):
        return f"Ignored conversational chatter/complaint: '{raw[:36]}'"
    if len(norm_full) > 100 or (len(norm_full) > 75 and any(p in raw for p in ("？", "?"))):
        return f"Ignored multi-clause speech ({len(norm_full)} chars)"
    return None


# ---------------------------------------------------------------------------
# API Config Loader (config.json or standard env vars — zero hardcoded paths!)
# ---------------------------------------------------------------------------

def load_config() -> Dict[str, str]:
    cfg = {
        "api_key": os.environ.get("SNAPCAST_API_KEY") or os.environ.get("OPENAI_API_KEY") or "",
        "base_url": os.environ.get("SNAPCAST_BASE_URL") or "https://api.openai.com/v1",
        "model": os.environ.get("SNAPCAST_MODEL") or "gpt-4o-mini",
    }
    with _STORE_LOCK:
        if os.path.isfile(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                if isinstance(data, dict):
                    for k in ("api_key", "base_url", "model"):
                        if data.get(k):
                            cfg[k] = str(data[k]).strip()
            except Exception:
                pass
    return cfg


def save_config(api_key: Optional[str] = None, base_url: Optional[str] = None, model: Optional[str] = None) -> Dict[str, str]:
    with _STORE_LOCK:
        cfg = load_config()
        if api_key is not None and api_key.strip() and not api_key.startswith("***"):
            cfg["api_key"] = api_key.strip()
        if base_url is not None and base_url.strip():
            cfg["base_url"] = base_url.strip()
        if model is not None and model.strip():
            cfg["model"] = model.strip()
        _atomic_write_json(CONFIG_PATH, cfg)
        return cfg


# ---------------------------------------------------------------------------
# Thread-Safe Skill Store & Live Stats
# ---------------------------------------------------------------------------

_REMOVED_SEEDS_PATH = os.path.join(ROOT_DIR, "skills", "removed_seeds.json")


def _merge_new_seeds(data: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Add seeds shipped in newer versions (and new trigger phrases) to an existing skill store; respect user deletions."""
    try:
        removed = set(json.load(open(_REMOVED_SEEDS_PATH, "r", encoding="utf-8")))
    except Exception:
        removed = set()
    by_id = {s.get("id"): s for s in data if isinstance(s, dict)}
    changed = False
    for seed in _SEED_SKILLS:
        sid = seed["id"]
        cur = by_id.get(sid)
        if cur is None:
            if sid not in removed:
                data.append(copy.deepcopy(seed))
                changed = True
        elif cur.get("source") == "seed":
            have = set(cur.get("triggers") or [])
            extra = [t for t in seed["triggers"] if t not in have]
            if extra:
                cur["triggers"] = list(cur.get("triggers") or []) + extra
                changed = True
    if changed:
        try:
            _atomic_write_json(SKILLS_PATH, data)
        except Exception:
            pass
    return data


def load_skills() -> List[Dict[str, Any]]:
    with _STORE_LOCK:
        if os.path.isfile(SKILLS_PATH):
            try:
                with open(SKILLS_PATH, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                if isinstance(data, list) and data:
                    return _merge_new_seeds(data)
            except Exception:
                # Quarantine corrupt file instead of silently wiping!
                try:
                    os.replace(SKILLS_PATH, SKILLS_PATH + f".corrupt.{int(time.time())}")
                except Exception:
                    pass
        fresh = copy.deepcopy(_SEED_SKILLS)
        _atomic_write_json(SKILLS_PATH, fresh)
        return fresh


def save_skills(skills: List[Dict[str, Any]]) -> None:
    with _STORE_LOCK:
        _atomic_write_json(SKILLS_PATH, skills)


def reset_skills_to_seed() -> List[Dict[str, Any]]:
    with _STORE_LOCK:
        fresh = copy.deepcopy(_SEED_SKILLS)
        _atomic_write_json(SKILLS_PATH, fresh)
        return fresh


def delete_skill_by_id(skill_id: str) -> List[Dict[str, Any]]:
    with _STORE_LOCK:
        if str(skill_id).startswith("seed_"):
            try:
                try:
                    rem = set(json.load(open(_REMOVED_SEEDS_PATH, "r", encoding="utf-8")))
                except Exception:
                    rem = set()
                rem.add(skill_id)
                _atomic_write_json(_REMOVED_SEEDS_PATH, sorted(rem))
            except Exception:
                pass
        skills = [s for s in load_skills() if s.get("id") != skill_id]
        if not skills:
            skills = copy.deepcopy(_SEED_SKILLS)
        _atomic_write_json(SKILLS_PATH, skills)
        return skills


def load_stats() -> Dict[str, Any]:
    default = {"total_runs": 0, "zero_token_runs": 0, "compiled_count": 0, "last_tokens": 0, "tokens_used": 0, "tokens_saved": 0}
    with _STORE_LOCK:
        if os.path.isfile(STATS_PATH):
            try:
                with open(STATS_PATH, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                if isinstance(data, dict):
                    default.update(data)
            except Exception:
                pass
        return default


def _bump_stats(zero_token: bool = False, compiled: bool = False, tokens_used: int = 0) -> Dict[str, Any]:
    with _STORE_LOCK:
        st = load_stats()
        st["total_runs"] += 1
        if zero_token:
            st["zero_token_runs"] += 1
            st["tokens_saved"] += 2500
        if compiled:
            st["compiled_count"] += 1
        tok = int(tokens_used or 0)
        st["last_tokens"] = tok
        st["tokens_used"] += tok
        _atomic_write_json(STATS_PATH, st)
        return st


# ---------------------------------------------------------------------------
# Parameterized 0-Token Templates (Instant, Zero Hallucination!)
# ---------------------------------------------------------------------------

_DRIVE_RE = re.compile(r"(?:进入|打开|去|切换到|open|go to)\s*([a-zA-Z])\s*(?:盘|drive|:)$", re.IGNORECASE)
_REGION_SCROLL_RE = re.compile(
    r"(左边栏|右边栏|中间|主区域|left\s*pane|right\s*pane|sidebar|center).{0,6}(上|下|up|down|滚|滑|拉)|"
    r"(上|下|up|down|滚|滑|拉).{0,6}(左边栏|右边栏|中间|主区域|left\s*pane|right\s*pane|sidebar|center)",
    re.IGNORECASE,
)
_MOVE_WIN_RE = re.compile(
    r"(?:把?(?:这个|当前|该)?(?:窗口|界面|页面|文件夹|对话框|弹窗|东西)?\s*)?"
    r"(?:(往|向)(上|下|左|右)\s*(?:拖|移|挪|拉|摆)|"
    r"(?:拖|移|挪|放)(?:到|至)?\s*(?:屏幕)?(中间|居中|正中|最上面|顶部)|"
    r"(窗口)?(居中|最大化|最小化|全屏)|"
    r"move\s+(?:window\s+)?(up|down|left|right|center|top)|"
    r"(maximize|minimize)\s+window)",
    re.IGNORECASE,
)
_LAUNCH_APP_RE = re.compile(r"^(?:打开|启动|切换到|切到|点击桌面上的|点击桌面的|点开桌面上的|点开桌面的|focus|switch to|open|launch)\s*([a-zA-Z0-9\u4e00-\u9fff ._+-]{2,36})$", re.IGNORECASE)
_BA_LAUNCH_RE = re.compile(r"^(?:把)?(?:桌面上的|桌面的)?(?:这个|那个)?\s*([a-zA-Z0-9\u4e00-\u9fff ._+-]{2,36}?)\s*(?:打开|点开|启动)$", re.IGNORECASE)
_CLOSE_WIN_RE = re.compile(
    r"^(?:再)?(?:把)?(?:现在的|当前的|这个|那个|的)?\s*([a-zA-Z0-9\u4e00-\u9fff ._+-]{0,20}?)\s*(?:关掉|关闭)$|"
    r"^(?:关掉|关闭)\s*(?:现在的|当前的|这个|那个|的)?\s*([a-zA-Z0-9\u4e00-\u9fff ._+-]{1,20})$",
    re.IGNORECASE,
)
_KNOWN_CLOSE_TARGETS = {"窗口", "应用", "软件", "程序", "浏览器", "edge", "chrome", "ppt", "powerpoint", "word", "excel", "记事本", "notepad", "资源管理器", "文件夹"}


def _try_parameterized_0t(utterance: str, ctx: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Deterministic 0-Token parameterized skills (drives, region scroll, app launch/focus)."""
    low = _preprocess_utterance(utterance)
    if _NEGATION_RE.search(low):
        return None
    stripped = _FILLER_PREFIX_RE.sub("", _FILLER_SUFFIX_RE.sub("", low.strip(" 。,.!?！？")))
    cur_cls = str((ctx or {}).get("class_name") or "").lower()
    in_file_view = cur_cls in ("#32770", "cabinetwclass")

    # 1. Open any drive (进入C盘 / 打开D盘 / open E drive)
    m_drv = _DRIVE_RE.search(stripped)
    if m_drv:
        drv = m_drv.group(1).upper()
        return {
            "id": f"param_drive_{drv}",
            "label": f"Open Drive {drv}:\\",
            "steps": [{"kind": "open_drive", "args": {"drive": drv}}],
        }

    # 2. Region-aware scroll (把左边栏往下滑 / 右边栏往上滑)
    m_reg = _REGION_SCROLL_RE.search(low)
    if m_reg:
        reg_word = (m_reg.group(1) or m_reg.group(4) or "").lower()
        if any(k in reg_word for k in ("左", "left", "sidebar")):
            region = "left"
        elif any(k in reg_word for k in ("右", "right")):
            region = "right"
        else:
            region = "center"
        is_up = any(k in low for k in ("往上", "向上", "上滑", "上滚", "up"))
        amount = 460 if is_up else -460
        return {
            "id": f"param_scroll_{region}_{'up' if is_up else 'down'}",
            "label": f"Scroll {region.title()} Pane {'Up' if is_up else 'Down'}",
            "steps": [{"kind": "scroll", "args": {"amount": amount, "region": region}}],
        }

    # 2.5 Move / position active window (把这个文件夹往上拖一拖 / 最大化浏览器 / 窗口居中 / 最大化)
    m_mv = _MOVE_WIN_RE.search(low)
    if m_mv and not any(k in low for k in ("左边栏", "右边栏", "滚动", "滑块", "slider", "scroll")):
        dir_map = {"上": "up", "下": "down", "左": "left", "右": "right", "中间": "center", "居中": "center", "正中": "center", "最上面": "top", "顶部": "top", "最大化": "maximize", "全屏": "maximize", "最小化": "minimize"}
        tok = (m_mv.group(2) or m_mv.group(3) or m_mv.group(5) or m_mv.group(6) or m_mv.group(7) or "").lower()
        direction = dir_map.get(tok, tok)
        if direction in ("up", "down", "left", "right", "center", "top", "maximize", "minimize"):
            target_app = ""
            for app_kw in ("浏览器", "edge", "chrome", "ppt", "powerpoint", "word", "excel", "记事本", "notepad", "资源管理器"):
                if app_kw in low:
                    target_app = app_kw
                    break
            return {
                "id": f"param_move_win_{direction}",
                "label": f"Move Window {direction.title()}",
                "steps": [{"kind": "move_window", "args": {"direction": direction, "amount_dp": 220, "target_app": target_app}}],
            }

    # 2.6 Close active or named app window ("把PPT关掉" / "再把现在的浏览器关掉" / "关掉窗口")
    m_cls = _CLOSE_WIN_RE.match(stripped)
    if m_cls and not any(k in stripped for k in ("标签", "网页", "弹窗", "提示", "tab")):
        cls_target = (m_cls.group(1) or m_cls.group(2) or "").strip().lower()
        if cls_target in _KNOWN_CLOSE_TARGETS:
            steps_cls: List[Dict[str, Any]] = []
            if cls_target not in ("窗口", "应用", "软件", "程序", "文件夹"):
                steps_cls.append({"kind": "focus", "args": {"keyword": cls_target}})
            steps_cls.append({"kind": "hotkey", "args": {"combo": "alt+f4"}})
            return {
                "id": f"param_close_{win_driver._norm_app_key(cls_target) or 'win'}",
                "label": f"Close {cls_target or 'Window'} (Alt+F4)",
                "steps": steps_cls,
            }

    # 3. Launch or Focus any app / Desktop file ("打开桌面的 Foundation Slides" / "把桌面的 Foundation PPT 打开")
    # Inside #32770 Open/Save dialog or Explorer, "打开 Projects" means opening a folder via OCR, NOT launching an app!
    m_app = _LAUNCH_APP_RE.match(stripped) or _BA_LAUNCH_RE.match(stripped)
    if m_app:
        raw_t = m_app.group(1).strip()
        prefer_desktop = ("桌面" in low) or ("desktop" in low)
        is_explicit_switch = stripped.startswith(("切换到", "切到", "switch to", "focus"))
        if in_file_view and not prefer_desktop and not is_explicit_switch:
            return None
        target = re.sub(r"^(?:桌面上的|桌面的|界面的|屏幕上的|任务栏的|上面的|那个|这个)\s*", "", raw_t)
        target = re.sub(r"(?:就是那个.*|那个文件)$", "", target).strip()
        # Don't intercept in-app UI controls ("打开新标签页" / "切换到XX模块" / "打开设置")
        if target and not any(k in target for k in ("标签", "网页", "文件", "设置", "菜单", "搜索", "模块", "页面", "面板", "按钮", "选项", "tab", "file", "setting", "module", "panel", "button", "page")):
            return {
                "id": f"param_app_{win_driver._norm_app_key(target)}",
                "label": f"Open / Focus {target}",
                "steps": [{"kind": "launch", "args": {"app": target, "prefer_desktop": prefer_desktop}}],
            }
    return None


# ---------------------------------------------------------------------------
# Hardened Fuzzy Matcher (Negation + Entity + Direction Guards)
# ---------------------------------------------------------------------------

_OPPOSITE_PAIRS = [
    ("上", "下"), ("左", "右"), ("大", "小"), ("开", "关"),
    ("导入", "导出"), ("开始", "暂停"), ("开始", "停止"), ("确认", "取消"), ("确定", "取消"), ("前进", "后退"), ("登录", "退出"),
    ("up", "down"), ("left", "right"), ("in", "out"), ("import", "export"), ("start", "stop"),
]
_ENTITY_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)


def _has_conflict(q_raw: str, t_raw: str) -> bool:
    # Negation polarity must match
    if bool(_NEGATION_RE.search(q_raw)) != bool(_NEGATION_RE.search(t_raw)):
        return True
    # Alphanumeric entities (drive letters, tab numbers, app names) must match if present
    q_ent = set(_ENTITY_RE.findall(q_raw.lower()))
    t_ent = set(_ENTITY_RE.findall(t_raw.lower()))
    if (q_ent or t_ent) and q_ent != t_ent:
        return True
    # Opposite directional/polarity tokens must never collide
    ql, tl = q_raw.lower(), t_raw.lower()
    for a, b in _OPPOSITE_PAIRS:
        if (a in ql and b in tl and b not in ql) or (b in ql and a in tl and a not in ql):
            return True
    return False


def _match_compiled_skill(skills: List[Dict[str, Any]], app: str, utterance: str, title: str = "", window_class: str = "") -> Optional[Dict[str, Any]]:
    q_pre = _preprocess_utterance(utterance)
    q = _norm(q_pre)
    if len(q) < 2:
        return None
    title_low = str(title or "").lower()
    cur_cls = str(window_class or "").lower()
    best: Optional[Dict[str, Any]] = None
    best_score = 0.0
    best_is_app = False
    for sk in skills:
        sk_app = str(sk.get("app") or "*").lower()
        if sk_app != "*" and sk_app != app.lower():
            continue
        sk_cls = str(sk.get("window_class") or "").lower()
        # Hard #32770 modal dialog isolation boundary: never cross-fire skills between Open/Save dialogs and main windows!
        if cur_cls == "#32770":
            if sk_app != "*" and sk_cls != "#32770":
                continue
        elif sk_cls == "#32770":
            continue
        # Guard Win+D ("Show Desktop") inside Explorer / File Dialogs when user says "进入桌面" / "去桌面"
        if sk.get("id") == "seed_desktop" and cur_cls in ("#32770", "cabinetwclass"):
            continue
        sk_th = str(sk.get("title_hint") or "").strip().lower()
        if sk_th and sk_th not in title_low:
            continue
        is_app_specific = (sk_app == app.lower())
        for trig in (sk.get("triggers") or []):
            t_pre = _preprocess_utterance(trig)
            t = _norm(t_pre)
            if len(t) < 2:
                continue
            if _has_conflict(q_pre, t_pre):
                continue
            if q == t:
                sc = 1.0
            else:
                qi, ti = _norm_intent(q_pre), _norm_intent(t_pre)
                if qi == ti and len(qi) >= 3:
                    sc = 0.96
                else:
                    sc = max(
                        difflib.SequenceMatcher(None, q, t).ratio(),
                        difflib.SequenceMatcher(None, qi, ti).ratio() * 0.95,
                    )
            # App specificity is ONLY a tie-breaker above the 0.86 threshold!
            if sc >= 0.86 and (sc > best_score or (sc == best_score and is_app_specific and not best_is_app)):
                best_score = sc
                best = sk
                best_is_app = is_app_specific
    return best


# ---------------------------------------------------------------------------
# Fast LLM Compiler & Cursor-Scoped Micro-Tools
# ---------------------------------------------------------------------------

def _call_anthropic_messages(cfg: Dict[str, Any], system_prompt: str, user_prompt: str, image_b64: Optional[str], max_tokens: int) -> Tuple[str, int]:
    """Native Anthropic Claude /v1/messages adapter (zero extra SDK required)."""
    import urllib.request
    base = str(cfg.get("base_url") or "https://api.anthropic.com").rstrip("/")
    url = base if base.endswith("/messages") else (base + ("/messages" if base.endswith("/v1") else "/v1/messages"))
    blocks: List[Dict[str, Any]] = [{"type": "text", "text": user_prompt}]
    if image_b64 and image_b64.startswith("data:image/"):
        header, b64_data = image_b64.split(",", 1)
        media_type = header.split(";")[0].replace("data:", "") or "image/jpeg"
        blocks.append({"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64_data}})
    body = json.dumps({
        "model": cfg["model"],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "system": system_prompt,
        "messages": [{"role": "user", "content": blocks}],
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-api-key": cfg["api_key"],
            "anthropic-version": "2023-06-01",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15.0) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    parts = [b.get("text", "") for b in (data.get("content") or []) if isinstance(b, dict) and b.get("type") == "text"]
    txt = "".join(parts).strip()
    u = data.get("usage") or {}
    toks = int(u.get("input_tokens", 0) or 0) + int(u.get("output_tokens", 0) or 0)
    return txt, toks or 280


def _call_fast_llm(system_prompt: str, user_prompt: str, image_b64: Optional[str] = None, max_tokens: int = 320) -> Tuple[str, int]:
    from openai import OpenAI
    cfg = load_config()
    base_url = str(cfg.get("base_url") or "").strip()
    api_key = str(cfg.get("api_key") or "").strip()
    is_local = ("127.0.0.1" in base_url) or ("localhost" in base_url)
    if not api_key and not is_local:
        raise RuntimeError("API key not configured. Set it in SnapCast Settings.")
    # Native Anthropic Claude protocol detection
    if "anthropic.com" in base_url.lower():
        return _call_anthropic_messages(cfg, system_prompt, user_prompt, image_b64, max_tokens)
    client = OpenAI(api_key=api_key or "ollama", base_url=base_url, timeout=15.0)
    content: Any = user_prompt
    if image_b64:
        content = [
            {"type": "text", "text": user_prompt},
            {"type": "image_url", "image_url": {"url": image_b64}},
        ]
    kw: Dict[str, Any] = {
        "model": cfg["model"],
        "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": content}],
        "temperature": 0.0,
        "max_tokens": max_tokens,
    }
    try:
        resp = client.chat.completions.create(**kw, extra_body={"enable_thinking": False})
    except Exception as e:
        # Only retry without extra_body if provider rejected the parameter (400/422)
        el = str(e).lower()
        if "400" in el or "422" in el or "extra_body" in el or "enable_thinking" in el or "unrecognized" in el:
            resp = client.chat.completions.create(**kw)
        else:
            raise
    txt = (resp.choices[0].message.content or "").strip()
    usage = getattr(resp, "usage", None)
    toks = int(getattr(usage, "total_tokens", 0) or 280)
    return txt, toks


_CURSOR_TOOL_PATTERNS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"(?:翻译成英文|翻成英文|translate\s+(?:this\s+)?to\s+english)", re.I), "Translate the following text cleanly into natural English. Return ONLY the translation:"),
    (re.compile(r"(?:翻译成中文|翻成中文|翻译一下|translate\s+(?:this\s+)?to\s+chinese)", re.I), "将以下内容精准自然地翻译成中文，只输出译文："),
    (re.compile(r"(?:总结这段|概括一下|总结一下|summarize\s+this|tldr)", re.I), "Summarize the following text in 2 concise bullet points:"),
    (re.compile(r"(?:解释这段|解释代码|explain\s+this|explain\s+code)", re.I), "Briefly explain what this text/code does in 2 sentences:"),
]


def _try_cursor_text_tool(utterance: str, ctx: Dict[str, Any], dry_run: bool) -> Optional[Dict[str, Any]]:
    if _NEGATION_RE.search(utterance):
        return None
    mode = None
    for pat, prompt in _CURSOR_TOOL_PATTERNS:
        if pat.search(utterance):
            mode = prompt
            break
    if not mode:
        return None

    t0 = time.perf_counter()
    try:
        if dry_run:
            return {
                "ok": True, "tier": "cursor_tool", "compiled": False, "tokens": 0, "elapsed_ms": 1,
                "label": "[DRY-RUN] Cursor Selection Tool", "steps_log": ["[DRY-RUN] Copy selection -> process"],
                "stats": load_stats(),
            }
        # Restore focus to target window & verify clipboard actually changed (never leak stale passwords!)
        if ctx.get("hwnd"):
            win_driver.restore_window_focus(ctx["hwnd"])
        seq_before = win_driver.get_clipboard_seq()
        win_driver.press_hotkey("ctrl+c")
        changed = False
        for _ in range(10):
            time.sleep(0.025)
            if win_driver.get_clipboard_seq() != seq_before:
                changed = True
                break
        if not changed:
            return {"ok": False, "error": "No text selected under cursor (clipboard unchanged — refusing to send stale clipboard)."}
        clip = win_driver.get_clipboard_text().strip()
        if not clip:
            return {"ok": False, "error": "Selected text is empty."}
        out_txt, toks = _call_fast_llm(mode, clip[:2500], max_tokens=280)
        if out_txt:
            win_driver.set_clipboard_text(out_txt)
        ms = max(1, int((time.perf_counter() - t0) * 1000))
        st = _bump_stats(tokens_used=toks)
        return {
            "ok": True, "tier": "cursor_tool", "compiled": False, "tokens": toks, "elapsed_ms": ms,
            "label": "Cursor Selection Processed (Copied)", "output_text": out_txt,
            "steps_log": [f"Processed {len(clip)} chars -> copied result"], "stats": st,
        }
    except Exception as e:
        return {"ok": False, "error": f"Cursor tool failed: {e}"}


_DYNAMIC_MODAL_LABELS = {"确定", "确认", "取消", "打开", "保存", "关闭", "是", "否", "继续", "ok", "cancel", "yes", "no", "open", "save"}


def _should_cache_skill(clean: str, steps: List[Dict[str, Any]], dry_run: bool, guarded: bool, ctx: Optional[Dict[str, Any]] = None) -> bool:
    if dry_run or guarded or not steps or win_driver.PREVIEW_MODE == "mark":
        return False
    norm_q = _norm(clean)
    if len(norm_q) < 2 or len(norm_q) > 22 or norm_q in _BARE_STOPWORDS:
        return False
    # Never cache one-off typed payloads (e.g. "搜索 AI" / "搜索 天气")
    if any(str((s or {}).get("kind") or "").lower() == "type" for s in steps):
        return False
    has_click_rel = any(str((s or {}).get("kind") or "").lower() == "click_rel" for s in steps)
    if has_click_rel:
        cur_cls = str((ctx or {}).get("class_name") or "").lower()
        # Never cache fixed (rx, ry) inside dynamic file dialogs / Explorer — fast 0-token OCR locates them live!
        if cur_cls in ("#32770", "cabinetwclass"):
            return False
        # Never cache generic ephemeral modal buttons whose screen coordinates vary per popup
        stripped = _ACTION_VERB_PREFIX_RE.sub("", norm_q)
        if stripped in _DYNAMIC_MODAL_LABELS or norm_q in _DYNAMIC_MODAL_LABELS:
            return False
    return True


def _clean_aliases(aliases: Any, clean: str) -> List[str]:
    """Validate LLM-suggested synonym phrasings so one compile teaches several ways of saying it (0 extra calls)."""
    if not isinstance(aliases, list):
        return []
    try:
        existing = [_norm(t) for s in load_skills() for t in (s.get("triggers") or [])]
    except Exception:
        existing = []
    own = _norm(clean)
    out: List[str] = []
    for a in aliases[:4]:
        a = str(a or "").strip()
        n = _norm(a)
        if not (2 <= len(n) <= 14) or n == own or n in _BARE_STOPWORDS or re.search(r"\d", a):
            continue
        if _NEGATION_RE.search(a) or is_non_command_chatter(a):
            continue
        if any(n == e or difflib.SequenceMatcher(None, n, e).ratio() >= 0.86 for e in existing):
            continue
        if all(_norm(o) != n for o in out):
            out.append(a)
    return out[:3]


def _upsert_skill(new_skill: Dict[str, Any]) -> None:
    with _STORE_LOCK:
        skills = load_skills()
        new_trig_norm = _norm((new_skill.get("triggers") or [""])[0])
        for s in skills:
            if (
                s.get("app") == new_skill.get("app")
                and s.get("title_hint", "") == new_skill.get("title_hint", "")
                and s.get("window_class", "") == new_skill.get("window_class", "")
                and s.get("steps") == new_skill.get("steps")
            ):
                trigs = s.setdefault("triggers", [])
                if all(_norm(t) != new_trig_norm for t in trigs):
                    trigs.append(new_skill["triggers"][0])
                s["hits"] = int(s.get("hits", 0)) + 1
                _atomic_write_json(SKILLS_PATH, skills)
                return
        # Remove any stale compiled skill with the exact same normalized trigger in the SAME app/window/class scope!
        skills = [
            s for s in skills
            if not (
                s.get("source") == "compiled"
                and s.get("app") == new_skill.get("app")
                and s.get("title_hint", "") == new_skill.get("title_hint", "")
                and s.get("window_class", "") == new_skill.get("window_class", "")
                and any(_norm(t) == new_trig_norm for t in (s.get("triggers") or []))
            )
        ]
        skills.insert(0, new_skill)
        _atomic_write_json(SKILLS_PATH, skills)


_OCR_CLICK_RE = re.compile(
    r"^(?:打开|点开|点击|点一下|点|按一下|按下|切换到|切到|进入|去|返回|回到|选择|选中|click|open|select|switch\s+to)\s*(.{2,24}?)(?:按钮|菜单|选项|模块|标签|面板|下拉框)?$",
    re.IGNORECASE,
)
_BARE_MODAL_BUTTON_RE = re.compile(
    r"^(?:确定|确认|取消|继续|应用|下一步|上一步|完成|同意|允许|拒绝|重试|忽略|apply|next|continue|retry)$",
    re.IGNORECASE,
)
_EXPLICIT_TYPE_RE = re.compile(
    r"(?:输入|输|打字|打上|敲|写入|写|搜索|搜|查一下|搜一下|改成|改为|修改为|改|换成|换|"
    r"设为|设置为|设置成|设|调成|调为|调到|调|变成|填成|填写|填|范围|\d{2,4}\s*[-~到至]\s*\d{2,4}|"
    r"type|write|search|enter\s+text|set\s+to|change\s+to)",
    re.IGNORECASE,
)


def _try_ocr_click_0t(clean: str, ctx: Dict[str, Any], dry_run: bool) -> Optional[Dict[str, Any]]:
    """
    Tier 2.5 — Zero-Token Windows Native OCR Click:
    Locates exact visible UI text in the active target window at native resolution,
    clicks its exact center (smart single vs double-click for file lists!),
    verifies visible UI change, and caches ONLY verified non-ephemeral clicks!
    """
    if dry_run or _NEGATION_RE.search(clean) or _EXPLICIT_TYPE_RE.search(clean):
        return None
    low = _preprocess_utterance(clean)
    stripped = _FILLER_PREFIX_RE.sub("", _FILLER_SUFFIX_RE.sub("", low.strip(" 。,.!?！？")))
    m = _OCR_CLICK_RE.match(stripped)
    if m:
        raw_target = m.group(1).strip()
    elif _BARE_MODAL_BUTTON_RE.match(stripped):
        raw_target = stripped
    else:
        return None
    target_text = re.sub(r"^(?:那个|这个|上面的|下面的|左边的|右边的|左上角的|左下角的|右上角的|右下角的|蓝色的|红色的|绿色的)\s*", "", raw_target)
    if len(_norm(target_text)) < 2:
        return None
    if ctx.get("hwnd"):
        win_driver.restore_window_focus(ctx["hwnd"])
        ctx = win_driver.get_foreground_context()
    own_hwnd = win_driver.find_own_window_hwnd()
    own_rect = win_driver._window_rect(own_hwnd) if own_hwnd else None
    hit = win_ocr.find_ui_text_in_window(ctx.get("rect") or [], target_text, exclude_rect=own_rect)
    if not hit:
        return None
    cur_cls = str(ctx.get("class_name") or "").lower()
    cur_app = str(ctx.get("app") or "").lower()
    nx_f = float(hit["rx"]) / 1000.0
    ny_f = float(hit["ry"]) / 1000.0
    # Smart double-click: ONLY inside file-list panes of #32770 / Explorer (not nav tree, top toolbar, or bottom dialog buttons!) or Desktop icons
    if cur_app == "desktop":
        is_double = True
    elif cur_cls in ("#32770", "cabinetwclass"):
        is_double = (0.16 <= ny_f <= 0.84) and (nx_f >= 0.22)
    else:
        is_double = False
    steps = [{"kind": "click_rel", "args": {"rx": hit["rx"], "ry": hit["ry"], "button": "left", "double": is_double}}]
    # Innovation #3 (Hardened): Move cursor & settle hover BEFORE before_patch, then poll local + window-wide diff!
    rect = ctx.get("rect") or [0, 0, 1920, 1080]
    px = int(rect[0] + (rect[2] - rect[0]) * nx_f)
    py = int(rect[1] + (rect[3] - rect[1]) * ny_f)
    win_driver.user32.SetCursorPos(px, py)
    time.sleep(0.045)
    before_patch = win_driver.capture_patch_bytes(px, py)
    before_win_thumb = win_driver.capture_window_thumb_bytes(rect)
    before_hwnd = int(ctx.get("hwnd") or 0)
    before_title = str(ctx.get("title") or "")
    logs = [win_driver.execute_step(s, dry_run=False, target_ctx=ctx) for s in steps]
    if win_driver.PREVIEW_MODE == "mark":
        return {"label": f"OCR Mark '{hit['matched_text'][:24]}'", "skill_id": "", "compiled": False, "verified": True, "steps_log": logs, "context": ctx}
    verified = False
    for wait_s in (0.16, 0.24):
        time.sleep(wait_s)
        if win_driver.verify_ui_changed(before_patch, before_hwnd, before_title, px, py, before_win_thumb=before_win_thumb, target_rect=rect):
            verified = True
            break
    if not verified:
        # Never fake a green success on a dead OCR click — fall through to VLM fallback!
        return None
    title_hint = (ctx.get("title") or "").strip()[:36]
    skill_id = f"sk_{uuid.uuid4().hex[:10]}"
    label = f"OCR Click '{hit['matched_text'][:24]}'"
    cached = False
    if _should_cache_skill(clean, steps, dry_run=False, guarded=False, ctx=ctx):
        _upsert_skill({
            "id": skill_id,
            "app": ctx["app"],
            "title_hint": title_hint,
            "window_class": cur_cls,
            "triggers": [clean],
            "label": label,
            "steps": steps,
            "hits": 1,
            "source": "compiled",
        })
        cached = True
    return {"label": label, "skill_id": skill_id if cached else "", "compiled": cached, "verified": True, "steps_log": logs, "context": ctx}


def _execute_plan(
    steps: List[Dict[str, Any]],
    ctx: Dict[str, Any],
    dry_run: bool,
    confirmed: bool,
    label: str,
) -> Tuple[bool, Any]:
    """Check safety guard, restore target window focus if needed, and execute steps."""
    guard_reason = win_driver.check_steps_safety(steps, target_app=ctx.get("app", ""))
    if guard_reason and not confirmed:
        return False, {
            "ok": False,
            "requires_confirmation": True,
            "reason": guard_reason,
            "label": label,
            "planned_steps": steps,
            "context": ctx,
            "error": f"Safety Guard blocked: {guard_reason}. Click Confirm to run.",
        }
    win_driver.clear_abort()
    # Restore target app focus before sending hotkeys/clicks/typing/scroll/in-place drive nav/window move
    needs_focus = any(str(s.get("kind") or "").lower() in ("hotkey", "type", "scroll", "click", "click_rel", "drag_rel", "open_drive", "move_window") for s in steps)
    if not dry_run and needs_focus and ctx.get("hwnd"):
        win_driver.restore_window_focus(ctx["hwnd"])
    logs = [win_driver.execute_step(s, dry_run=dry_run, target_ctx=ctx) for s in steps[:12]]
    return True, logs


def _append_history(utterance: str, res: Dict[str, Any], dry_run: bool) -> None:
    if dry_run or win_driver.PREVIEW_MODE == "mark":
        return
    try:
        os.makedirs(os.path.dirname(HISTORY_PATH), exist_ok=True)
        entry = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "utterance": str(utterance or "")[:120],
            "ok": bool(res.get("ok")),
            "tier": res.get("tier", ""),
            "label": res.get("label", ""),
            "tokens": int(res.get("tokens") or 0),
            "app": (res.get("context") or {}).get("app", ""),
            "class_name": (res.get("context") or {}).get("class_name", ""),
            "steps_log": (res.get("steps_log") or [])[:12],
            "error": res.get("error", ""),
        }
        with _STORE_LOCK:
            lines: List[str] = []
            if os.path.isfile(HISTORY_PATH):
                with open(HISTORY_PATH, "r", encoding="utf-8") as fp:
                    lines = fp.readlines()[-99:]
            lines.append(json.dumps(entry, ensure_ascii=False) + "\n")
            with open(HISTORY_PATH, "w", encoding="utf-8") as fp:
                fp.writelines(lines)
    except Exception:
        pass


def run_command(
    utterance: str,
    dry_run: bool = False,
    use_crop_vision: bool = False,
    confirmed: bool = False,
) -> Dict[str, Any]:
    res = _run_command_inner(utterance, dry_run=dry_run, use_crop_vision=use_crop_vision, confirmed=confirmed)
    _append_history(utterance, res, dry_run=dry_run)
    return res


def _run_command_inner(
    utterance: str,
    dry_run: bool = False,
    use_crop_vision: bool = False,
    confirmed: bool = False,
) -> Dict[str, Any]:
    """
    SnapCast V2 Main Execution Entry:
      0. Chatter / complaint / fragment rejection gate (0 tokens, zero side effects)
      1. Parameterized 0-Token Templates (drives, region scroll, app launch/focus)
      2. 0-Token Compiled Skill Cache (hardened negation/entity/direction guards)
      3. Cursor-Scoped Text Tool (clipboard-sequence verified)
      4. Fast LLM Compiler (~280 tokens, open-window aware, strict Safety Guard, atomic cache)
    """
    clean = str(utterance or "").strip()
    chatter_reason = is_non_command_chatter(clean)
    if chatter_reason:
        return {"ok": False, "ignored": True, "error": chatter_reason}

    t0 = time.perf_counter()
    ctx = win_driver.get_foreground_context()

    # 1) PARAMETERIZED 0-TOKEN TEMPLATES (drives, left/right pane scroll, app launch/focus)
    param_hit = _try_parameterized_0t(clean, ctx=ctx)
    if param_hit:
        try:
            ok, payload = _execute_plan(param_hit["steps"], ctx, dry_run=dry_run, confirmed=confirmed, label=param_hit["label"])
            if not ok:
                return payload
            ms = max(1, int((time.perf_counter() - t0) * 1000))
            stats = _bump_stats(zero_token=True) if not dry_run else load_stats()
            return {
                "ok": True, "tier": "compiled_0t", "compiled": False, "skill_id": param_hit["id"],
                "label": param_hit["label"], "tokens": 0, "elapsed_ms": ms,
                "context": ctx, "steps_log": payload, "stats": stats,
            }
        except FileNotFoundError:
            # App not found in Start Menu / open windows -> fall through to OCR / VLM See-Once!
            pass
        except Exception as e:
            return {"ok": False, "error": str(e), "context": ctx}

    # 2) 0-TOKEN COMPILED SKILL CACHE
    skills = load_skills()
    hit = _match_compiled_skill(skills, ctx["app"], clean, title=ctx.get("title", ""), window_class=ctx.get("class_name", ""))
    if hit:
        try:
            hit_steps = hit.get("steps", [])
            first_c = next((s for s in hit_steps if str((s or {}).get("kind") or "").lower() == "click_rel"), None)
            bp = bt = None
            cpx = cpy = 0
            crect = ctx.get("rect") or [0, 0, 1920, 1080]
            if not dry_run and hit.get("source") == "compiled" and first_c is not None:
                cargs = first_c.get("args") or {}
                cpx = int(crect[0] + (crect[2] - crect[0]) * (float(cargs.get("rx", 500)) / 1000.0))
                cpy = int(crect[1] + (crect[3] - crect[1]) * (float(cargs.get("ry", 500)) / 1000.0))
                win_driver.user32.SetCursorPos(cpx, cpy)
                time.sleep(0.035)
                bp = win_driver.capture_patch_bytes(cpx, cpy)
                bt = win_driver.capture_window_thumb_bytes(crect)
            ok, payload = _execute_plan(hit_steps, ctx, dry_run=dry_run, confirmed=confirmed, label=hit.get("label") or clean)
            if not ok:
                return payload
            # Self-healing cache check: if a compiled click_rel produced zero UI change, auto-evict and fall through to live OCR!
            if not dry_run and win_driver.PREVIEW_MODE != "mark" and hit.get("source") == "compiled" and first_c is not None:
                time.sleep(0.16)
                if not win_driver.verify_ui_changed(bp, int(ctx.get("hwnd") or 0), str(ctx.get("title") or ""), cpx, cpy, before_win_thumb=bt, target_rect=crect):
                    delete_skill_by_id(hit["id"])
                    raise RuntimeError("Stale cached click_rel evicted")
            if not dry_run:
                with _STORE_LOCK:
                    cur = load_skills()
                    for s in cur:
                        if s.get("id") == hit["id"]:
                            s["hits"] = int(s.get("hits", 0)) + 1
                            break
                    _atomic_write_json(SKILLS_PATH, cur)
            ms = max(1, int((time.perf_counter() - t0) * 1000))
            stats = _bump_stats(zero_token=True) if not dry_run else load_stats()
            return {
                "ok": True, "tier": "compiled_0t", "compiled": False, "skill_id": hit["id"],
                "label": hit.get("label") or clean, "tokens": 0, "elapsed_ms": ms,
                "context": ctx, "steps_log": payload, "stats": stats,
            }
        except Exception:
            # Evict broken compiled skill so it doesn't stay poisoned forever!
            if hit.get("source") == "compiled" and not dry_run:
                delete_skill_by_id(hit["id"])

    # 3) CURSOR-SCOPED SELECTION TOOL
    cur_res = _try_cursor_text_tool(clean, ctx, dry_run=dry_run)
    if cur_res is not None:
        cur_res["context"] = ctx
        return cur_res

    # 3.5) 0-TOKEN WINDOWS NATIVE OCR EXACT TEXT CLICK (Zero pixel drift, 0 Tokens, offline!)
    ocr_hit = _try_ocr_click_0t(clean, ctx, dry_run=dry_run)
    if ocr_hit is not None:
        ms = max(1, int((time.perf_counter() - t0) * 1000))
        stats = _bump_stats(zero_token=True)
        return {
            "ok": True, "tier": "compiled_0t", "compiled": ocr_hit.get("compiled", False),
            "verified": ocr_hit.get("verified", True), "skill_id": ocr_hit["skill_id"],
            "label": ocr_hit["label"], "tokens": 0, "elapsed_ms": ms,
            "context": ocr_hit["context"], "steps_log": ocr_hit["steps_log"], "stats": stats,
        }

    # 4) SEE-ONCE VISUAL + OS ACTION COMPILER (fallback for pure icon buttons & multi-stage workflows)
    open_wins = win_driver.list_open_windows(limit=10)
    wins_str = ", ".join(f"{w['app']}:{w['title'][:24]}" for w in open_wins) or "none"
    if not dry_run and ctx.get("hwnd"):
        win_driver.restore_window_focus(ctx["hwnd"])
        ctx = win_driver.get_foreground_context()
    sys_prompt = (
        "You are SnapCast V3, a See-Once Windows OS & GUI Action Compiler. Compile the user's command into 1-10 deterministic steps.\n"
        'Output ONLY valid JSON: {"label":"short title","app_scope":"* or exact exe","title_hint":"optional short window keyword","aliases":["2-3 other short ways a user might say this SAME command"],"done":true,"next_goal":"","steps":[...]}.\n'
        "Allowed step kinds:\n"
        '- {"kind":"click_rel","args":{"rx":0..1000,"ry":0..1000,"button":"left|right","double":false}}  (CLICK ANY BUTTON/TAB/ICON visible in the attached window screenshot! 0,0=top-left, 1000,1000=bottom-right of window)\n'
        '- {"kind":"hotkey","args":{"combo":"ctrl+s|alt+tab|win+d|ctrl+w|ctrl+t|ctrl+l|enter|vol_mute|..."}}\n'
        '- {"kind":"open_drive","args":{"drive":"C"}}\n'
        '- {"kind":"launch","args":{"app":"app name"}}\n'
        '- {"kind":"focus","args":{"keyword":"window title or exe"}}\n'
        '- {"kind":"click","args":{"button":"left|right","double":false,"region":"cursor|left|center|right"}}\n'
        '- {"kind":"scroll","args":{"amount":-420,"region":"cursor|left|center|right"}}\n'
        '- {"kind":"move_window","args":{"direction":"up|down|left|right|center|top|maximize|minimize","amount_dp":220}}\n'
        '- {"kind":"drag_rel","args":{"rx1":0..1000,"ry1":0..1000,"rx2":0..1000,"ry2":0..1000}}\n'
        '- {"kind":"type","args":{"text":"...","enter":false}}\n'
        '- {"kind":"wait","args":{"ms":150}}\n'
        "CRITICAL RULES:\n"
        "1. If the user wants to click a button, tab, module, menu, or UI control inside the currently active window (e.g. 'click Export', 'switch to Settings tab', '点击发送'), locate it in the attached window screenshot and emit `click_rel` with its exact center (rx, ry) in 0..1000! NEVER just emit `focus` when the window is already active!\n"
        "2. To change a numeric/text parameter input box (e.g. '把体积比改成0.3'), emit: click_rel on the input box -> hotkey ctrl+a -> type '0.3' with enter:true!\n"
        "3. To move/drag/reposition the active window itself, use `move_window` (never brittle title-bar drag); use `drag_rel` for sliders.\n"
        '4. NEVER put "\\n" inside type.text to submit; set "enter":true or add {"kind":"hotkey","args":{"combo":"enter"}}.\n'
        "5. For left/right sidebar scrolling, ALWAYS set region to 'left' or 'right'.\n"
        '6. If the input is chatter, a complaint, or not a Windows/GUI command, return {"steps":[]}.\n'
        '7. aliases: ONLY for generic reusable commands (no numbers/values/file names); synonyms in the SAME language as the command, each 2-12 chars. Use [] otherwise.\n'
        '8. Multi-stage UI rule: If the command requires opening/expanding a hidden panel, menu, or form first (e.g. "打开自定义范围输入2019-2023" where the year boxes only appear AFTER clicking "自定义范围"), emit ONLY the steps to reveal it plus a short `wait` (350ms), and set "done": false, "next_goal": "<exact remaining actions>". Otherwise set "done": true. For multi-field forms already visible on screen, emit all steps in order (e.g., click box1 -> ctrl+a -> type 2019 with enter:false -> click box2 -> ctrl+a -> type 2023 with enter:true or click Search).'
    )
    total_tokens = 0
    all_logs: List[str] = []
    all_steps: List[Dict[str, Any]] = []
    final_label = clean
    skill_id = f"sk_{uuid.uuid4().hex[:10]}"
    cached = False
    next_goal = ""
    try:
        for round_idx in range(3):
            if round_idx > 0:
                time.sleep(0.35)
                if ctx.get("hwnd"):
                    win_driver.restore_window_focus(ctx["hwnd"])
                ctx = win_driver.get_foreground_context()
            win_img_b64 = None if dry_run else (
                win_driver.capture_cursor_crop_b64(320)
                if (use_crop_vision and round_idx == 0)
                else win_driver.capture_window_b64(ctx.get("rect"), max_w=1280, quality=78)
            )
            if round_idx == 0:
                user_prompt = (
                    f"Target app: {ctx['app']} | Window: {ctx['title'][:50]} | Cursor: {ctx['cursor']}\n"
                    f"Open windows: {wins_str}\n"
                    f"Command: {clean}"
                )
            else:
                prev_summary = "; ".join(all_logs[-6:]) or "none"
                user_prompt = (
                    f"Target app: {ctx['app']} | Window: {ctx['title'][:50]} | Cursor: {ctx['cursor']}\n"
                    f"Open windows: {wins_str}\n"
                    f"Original command: {clean}\n"
                    f"Previous steps executed: {prev_summary}\n"
                    f"Remaining goal: {next_goal}"
                )
            raw, toks = _call_fast_llm(sys_prompt, user_prompt, image_b64=win_img_b64, max_tokens=520)
            total_tokens += toks
            m = re.search(r"\{[\s\S]*\}", raw)
            if not m:
                if round_idx == 0:
                    return {"ok": False, "error": "Compiler returned invalid JSON", "tokens": total_tokens}
                break
            obj = json.loads(m.group(0))
            steps = obj.get("steps") or []
            # Guardrail: if user only asked to open/click a UI element, NEVER allow hallucinated 'type' into textboxes!
            if not _EXPLICIT_TYPE_RE.search(clean):
                steps = [s for s in steps if str((s or {}).get("kind") or "").lower() != "type"]
            if not isinstance(steps, list) or not steps:
                if round_idx == 0:
                    return {"ok": False, "ignored": True, "error": "No deterministic OS action for this utterance", "tokens": total_tokens}
                break

            label = str(obj.get("label") or clean)[:48]
            final_label = label
            guard_reason = win_driver.check_steps_safety(steps, target_app=ctx.get("app", ""))
            # Capture pre-click visual patch + window thumb for Innovation #3 verification if VLM emitted click_rel
            first_click = next((s for s in steps if str((s or {}).get("kind") or "").lower() == "click_rel"), None)
            before_patch = None
            before_win_thumb = None
            px = py = 0
            vrect = ctx.get("rect") or [0, 0, 1920, 1080]
            if not dry_run and first_click is not None:
                cargs = first_click.get("args") or {}
                px = int(vrect[0] + (vrect[2] - vrect[0]) * (float(cargs.get("rx", 500)) / 1000.0))
                py = int(vrect[1] + (vrect[3] - vrect[1]) * (float(cargs.get("ry", 500)) / 1000.0))
                win_driver.user32.SetCursorPos(px, py)
                time.sleep(0.045)
                before_patch = win_driver.capture_patch_bytes(px, py)
                before_win_thumb = win_driver.capture_window_thumb_bytes(vrect)
            ok, payload = _execute_plan(steps, ctx, dry_run=dry_run, confirmed=confirmed, label=label)
            if not ok:
                payload["tokens"] = total_tokens
                return payload

            all_logs.extend(payload)
            all_steps.extend(steps)

            verified = True
            if not dry_run and first_click is not None:
                verified = False
                for wait_s in (0.16, 0.24):
                    time.sleep(wait_s)
                    if win_driver.verify_ui_changed(
                        before_patch, int(ctx.get("hwnd") or 0), str(ctx.get("title") or ""), px, py,
                        before_win_thumb=before_win_thumb, target_rect=vrect,
                    ):
                        verified = True
                        break
                if not verified:
                    all_logs.append("⚠ No visible UI change detected — skipped caching")

            is_done = bool(obj.get("done", True))
            next_goal = str(obj.get("next_goal") or "").strip()

            if round_idx == 0 and is_done:
                scope = str(obj.get("app_scope") or "*").lower()
                title_hint = str(obj.get("title_hint") or "").strip()[:24]
                has_click_rel = any(str(s.get("kind") or "").lower() == "click_rel" for s in steps)
                if has_click_rel and not scope.endswith(".exe") and ctx.get("app"):
                    scope = ctx["app"]
                if has_click_rel and not title_hint and ctx.get("title"):
                    title_hint = ctx["title"].split("—")[0].split("-")[0].strip()[:20]
                if verified and _should_cache_skill(clean, steps, dry_run=dry_run, guarded=bool(guard_reason), ctx=ctx):
                    new_skill = {
                        "id": skill_id,
                        "app": scope if (scope.endswith(".exe") or scope == "desktop") else "*",
                        "title_hint": title_hint,
                        "window_class": str(ctx.get("class_name") or "").lower(),
                        "triggers": [clean] + _clean_aliases(obj.get("aliases"), clean),
                        "label": label,
                        "steps": steps[:12],
                        "hits": 1,
                        "source": "compiled",
                    }
                    _upsert_skill(new_skill)
                    cached = True

            if dry_run or win_driver.PREVIEW_MODE == "mark" or is_done or not next_goal:
                break

        ms = max(1, int((time.perf_counter() - t0) * 1000))
        stats = _bump_stats(compiled=cached, tokens_used=total_tokens) if not dry_run else load_stats()
        return {
            "ok": True, "tier": "compiled_new", "compiled": cached, "skill_id": skill_id if cached else "",
            "label": final_label, "tokens": total_tokens, "elapsed_ms": ms,
            "context": ctx, "steps_log": all_logs, "stats": stats,
        }
    except Exception as e:
        return {"ok": False, "error": str(e), "context": ctx}

