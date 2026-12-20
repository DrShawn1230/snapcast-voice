<p align="center">
  <img src="assets/logo.png" width="128" alt="SnapCast logo">
</p>

<h1 align="center">SnapCast</h1>
<p align="center"><b>Windows 上的零 Token 语音 / GUI 动作编译器。</b><br>
第一次说，大模型帮你搞懂；再说一遍，本地毫秒级执行，不再调用 API。</p>

<p align="center"><a href="README.md">English</a> · 简体中文</p>

<p align="center"><img src="https://img.shields.io/badge/Built%20with-Google%20Antigravity-4285F4?style=flat-square&logo=google&logoColor=white" alt="Built with Google Antigravity"></p>

<p align="center"><img src="assets/demo.gif" width="760" alt="SnapCast demo"></p>

---

> **与 [Snapcast](https://github.com/snapcast/snapcast) 多房间音频项目无关。** 本项目是 Windows 语音 / GUI 自动化工具，只是名字相同。

## 为什么

大多数桌面 GUI Agent 每条指令都截图并调用视觉模型：慢（3–5 秒）、贵（每次约 2000 token）。
SnapCast 把指令当作代码：**编译一次，永久重放。**

| 情况 | 发生什么 | 成本 |
| :-- | :-- | :-- |
| 内置 / 已缓存的指令 | 本地匹配 → 快捷键、OCR 点击或已编译的点击 | **0 token，几十毫秒** |
| 第一次说新的话 | 一次大模型调用（窗口截图 + 你的话）→ 编译为本地技能 | 约 1–2k token，几秒 |
| 再说一次（或相近说法） | 模糊匹配 → 本地重放 | **0 token** |

技能保存在**你自己的电脑**上（`skills/compiled_skills.json`）。你的习惯说法会被自动学会；大模型还会在同一次调用里顺带给出几种同义说法，一次编译就能学会多种说法。

## 功能

- **语音或文字**：免提、按住说话、唤醒词三种模式。本地离线语音识别（`faster-whisper`，中英文，有 GPU 时自动加速）。
- **0 token 工具箱**：60+ 内置技能（浏览器标签页、窗口、音量、媒体、资源管理器、PowerPoint……），打开/关闭/聚焦应用，打开盘符和文件夹（包括“打开/保存”对话框内），移动/最大化窗口，分区滚动，修改数值。
- **原生 OCR 点击**：“点击导出”由 Windows 自带 OCR 解析，不调用模型。
- **点击前预览**：“标出后再点击”或“只标出（不点击）”会在目标处画圈，圈不会出现在截屏里，OCR 和视觉模型看不到。
- **自带模型**：OpenAI、Anthropic Claude、Gemini、通义千问、Kimi、DeepSeek、智谱 GLM、OpenRouter 或本地 Ollama（无需 Key），任何 OpenAI 兼容接口都可以。
- **灵动岛 + 完整控制台**：深/浅色主题，中/英文界面。

## 安全

- 危险快捷键和 shell 启动（`Shift+Del`、`Win+L`、`Win+R`、`cmd`、`powershell`……）需要你确认才会执行。
- **连按两次 `Esc`** 可中止任何正在执行的操作。
- *Dry-Run* 只校验指令，不真正执行。
- 本地 HTTP 接口仅绑定 `127.0.0.1`，每次启动随机 Token，严格校验 Host/Origin，限制请求大小。
- 启动应用不使用 `shell=True`；短文本用 `SendInput` 输入，不经过剪贴板。
- 截图**只会**发给你配置的模型接口，并且仅限没有缓存的指令。

> SnapCast 会模拟键盘和鼠标输入，部分杀毒软件可能误报。代码量很小，欢迎审阅。

## 快速开始（Windows 10/11，Python 3.10–3.12）

1. 下载解压或克隆仓库：
   ```powershell
   git clone https://github.com/DrShawn1230/snapcast-voice.git
   cd snapcast-voice
   ```
2. **直接双击 `start_snapcast.bat`。** 首次启动会自动创建 `venv` 虚拟环境并安装 `requirements.txt` 里的全部依赖。
3. 打开软件里的 **⚙ API** 选择模型服务商并填入 API Key（也可以复制 `config.example.json` 为 `config.json`）。

<details>
<summary>手动安装（可选）</summary>

```powershell
python -m venv venv
venv\Scripts\pip install -r requirements.txt
start_snapcast.bat
```
</details>

也可以在应用内 **⚙ API** 里选服务商预设，或用环境变量 `SNAPCAST_API_KEY`、`SNAPCAST_BASE_URL`、`SNAPCAST_MODEL` 配置。

**语音模型**：第一次使用语音会下载 Whisper 模型（CPU 用 `small` 约 0.5 GB；检测到 NVIDIA GPU 用 `large-v3-turbo` 约 1.5 GB）。打字指令无需下载，立即可用。要启用 GPU 语音识别，请安装 CUDA 12 运行库：`pip install nvidia-cublas-cu12 nvidia-cudnn-cu12`，否则自动回退到 CPU。

## 局限

- 仅支持 Windows。管理员权限的窗口需要 SnapCast 也以管理员运行才能控制。
- 游戏或屏蔽模拟输入的程序可能无效。
- 语音准确率取决于麦克风和环境声音。

## 致谢

本项目使用 **Google Antigravity** 协作构建。

## 许可证

MIT，见 [LICENSE](LICENSE)。


