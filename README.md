<p align="center">
  <img src="assets/logo.png" width="128" alt="SnapCast logo">
</p>

<h1 align="center">SnapCast</h1>
<p align="center"><b>A zero-token voice &amp; GUI action compiler for Windows.</b><br>
Say it once and an LLM figures it out. Say it again and it runs locally in milliseconds, with no API call.</p>

<p align="center">
  English · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center"><img src="https://img.shields.io/badge/Built%20with-Google%20Antigravity-4285F4?style=flat-square&logo=google&logoColor=white" alt="Built with Google Antigravity"></p>

<p align="center"><img src="assets/demo.gif" width="760" alt="SnapCast demo"></p>

---

> **Not related to the [Snapcast](https://github.com/snapcast/snapcast) multiroom audio project.** This is a Windows voice / GUI automation tool that just happens to share the name.

## Why

Most desktop GUI agents send a screenshot to a vision model on **every** command: slow (3–5 s) and expensive (~2,000 tokens each).
SnapCast treats a command like code: **compile once, replay forever.**

| Run | What happens | Cost |
| :-- | :-- | :-- |
| Built-in / cached command | Local match → hotkey, OCR click or compiled click | **0 tokens, tens of ms** |
| First time you say something new | One LLM call (window screenshot + your sentence) → compiled into a local skill | ~1–2k tokens, a few seconds |
| Same thing again (or a close paraphrase) | Fuzzy match → replay the skill locally | **0 tokens** |

Skills are stored on **your** machine (`skills/compiled_skills.json`). Your own phrasing is learned automatically; the LLM also returns a few paraphrases in the same call, so one compile teaches several ways of saying it.

## Features

- **Voice or text**: Hands-Free, Hold-to-Talk, or Wake-word. Local, offline speech recognition (`faster-whisper`, English + Chinese, GPU-accelerated when available).
- **0-token toolbox**: 60+ built-in skills (browser tabs, windows, volume, media, Explorer, PowerPoint…), open/close/focus apps, open drives and folders (also inside Open/Save dialogs), move/maximize windows, scroll panes, edit values.
- **Native OCR click**: "click Export" is resolved with Windows' built-in OCR, with no model call.
- **Preview before click**: *Highlight, then click* or *Mark only (no click)* draws a ring on the target. It is excluded from screen capture, so OCR and the VLM never see it.
- **Bring your own model**: OpenAI, Anthropic Claude, Gemini, Qwen, Kimi, DeepSeek, Zhipu GLM, OpenRouter, or local Ollama (no key needed). Any OpenAI-compatible endpoint works.
- **Dynamic Island + full console**: dark/light theme, English/Chinese UI.

## Safety

- Blocks dangerous shortcuts and shell launches (`Shift+Del`, `Win+L`, `Win+R`, `cmd`, `powershell`…) unless you confirm.
- **Press `Esc` twice** to abort any running action.
- *Dry-Run* validates a command without executing it.
- Local HTTP API is bound to `127.0.0.1` with a per-launch token, strict Host/Origin checks and bounded request sizes.
- Apps are launched without `shell=True`. Short text is typed with `SendInput` and never touches your clipboard.
- Screenshots go **only** to the model endpoint you configure, and only for commands that were not already cached.

> SnapCast simulates keyboard and mouse input. Some antivirus tools may flag that behavior. The code is small and fully open for review.

## Quick start (Windows 10/11, Python 3.10–3.12)

1. Download/unzip or clone the repo:
   ```powershell
   git clone https://github.com/DrShawn1230/snapcast-voice.git
   cd snapcast-voice
   ```
2. **Double-click `start_snapcast.bat`.** On the first launch, it automatically creates `venv` and installs all dependencies from `requirements.txt`.
3. Open **⚙ API** inside the app to choose a preset and enter your API key (or copy `config.example.json` to `config.json`).

<details>
<summary>Manual setup (optional)</summary>

```powershell
python -m venv venv
venv\Scripts\pip install -r requirements.txt
start_snapcast.bat
```
</details>

You can also configure the provider in the app (**⚙ API**, with presets), or via environment variables:

```powershell
$env:SNAPCAST_API_KEY="..."; $env:SNAPCAST_BASE_URL="https://api.openai.com/v1"; $env:SNAPCAST_MODEL="gpt-4o-mini"
```

**Speech model**: the first voice command downloads a Whisper model (`small` ≈ 0.5 GB on CPU; `large-v3-turbo` ≈ 1.5 GB when an NVIDIA GPU is detected). Typing commands works immediately. For GPU speech recognition, install the CUDA 12 runtime wheels: `pip install nvidia-cublas-cu12 nvidia-cudnn-cu12`. Without them SnapCast falls back to CPU.

## How it works

```text
utterance ─► normalize (ASR fixes, synonyms)
          ─► local skill match (seeds + your compiled skills, fuzzy ≥ 0.86)  ──► replay        [0 tokens]
          ─► OCR click on visible text                                       ──► click         [0 tokens]
          ─► LLM compiler (window screenshot) ──► steps ──► verify UI changed ──► cache skill   [first time only]
```

Click steps use window-relative coordinates (0–1000), so cached skills survive moving or resizing the window. A cached click that produces no visible change is evicted automatically.

## Project layout

```text
snapcast_app.py        local server + pywebview host
ui.html                island + console UI
core/win_driver.py     Win32 driver: input, focus, windows, dialogs, safety guard
core/skill_compiler.py skill store, matcher, LLM compiler
core/win_ocr.py        Windows built-in OCR
core/transcriber.py    local speech-to-text
core/overlay_marker.py click-target preview ring
skills/                runtime cache (gitignored)
```

## Limitations

- Windows only. Elevated (admin) windows cannot be controlled unless SnapCast also runs as admin.
- Games and apps that block synthetic input may ignore it.
- Voice accuracy depends on your microphone and background audio.

## Acknowledgments

Built with **Google Antigravity**.

## License

MIT, see [LICENSE](LICENSE).


