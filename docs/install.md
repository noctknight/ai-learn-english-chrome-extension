# 安装与使用

从零到「打开爱奇艺就能学」大约 10 分钟。全程只需要三样东西：**Python 3.12**、**Chrome**、**火山引擎方舟 API Key**。想做字幕音频自动校准的话再加一个 **ffmpeg**（不装也能学，只是字幕对不上画面时没法自动量偏移）。

> 安装之前请先读 [DISCLAIMER.md](../DISCLAIMER.md)：这个项目是个人学习用途，抓字幕、在播放页操控视频、调用方舟模型、保存学习数据都由你本人在自己设备上实施，请自备合法观看权限、字幕仅用于个人学习，作者不承担使用后果。继续往下装即视为接受。

- [1. 前置条件](#1-前置条件)
- [2. 五分钟 Quick Start](#2-五分钟-quick-start)
- [3. 拿一个方舟 API Key](#3-拿一个方舟-api-key)
- [4. macOS 分步安装](#4-macos-分步安装)
- [5. Windows 分步安装](#5-windows-分步安装)
- [6. 安装 Chrome 插件](#6-安装-chrome-插件)
- [7. 生成第一个学习计划](#7-生成第一个学习计划)
- [8. 每天怎么用](#8-每天怎么用)
- [9. 验证清单](#9-验证清单)
- [10. 升级与卸载](#10-升级与卸载)
- [11. 常见问题](#11-常见问题)

## 1. 前置条件

| 项 | 要求 | 说明 |
|---|---|---|
| 操作系统 | macOS 12+ / Windows 10 1809+ / Linux | 两平台都有脚本；Linux 用 `.sh` |
| Python | **3.12**（3.11 不行，3.13 未验证） | `sqlalchemy`/`pydantic` 版本按 3.12 锁定 |
| 浏览器 | Chrome / Edge / 其他 Chromium 内核 | 插件是 Manifest V3，Safari / Firefox 不支持 |
| 方舟 | 火山引擎账号 + API Key | 文本与音频模型都走方舟 |
| ffmpeg | 任意 6.0+ 版本 | 字幕音频校准的转码与静音切块；`brew install ffmpeg` / `winget install Gyan.FFmpeg`。找不到会自动退回 `pip` 装的 `imageio-ffmpeg` 自带二进制 |
| 磁盘 | 约 500 MB（venv + 依赖 + 数据库） | 字幕与事件流水另算；装了 faster-whisper 再加约 100 MB（含 `tiny.en` 模型 75 MB） |
| 网络 | 能访问 `ark.cn-beijing.volces.com` 与 `api.thesubtitledb.org` | 生成计划时需要下载字幕 |
| 端口 | 10000 以上随机一个（首次启动自动挑） | 记在 `~/.ai-english-coach/config.json`（Windows：`%USERPROFILE%\.ai-english-coach\config.json`），插件自动发现，不用手填 |

不需要：Docker、Node.js、数据库服务、任何云端账号。

> 只想看看代码不跑模型？把 `VOCAB_LLM_API_KEY` 留空也能启动，`/docs`、`/health`、词库 SRS 接口照常工作，只有计划生成与评分会报错。

## 2. 五分钟 Quick Start

**macOS / Linux**

```bash
git clone <repo-url> ai-learn-english-chrome-extension && cd ai-learn-english-chrome-extension
./scripts/setup.sh      # 建 venv、装依赖、生成 .env（会提示粘 API Key）
./scripts/dev.sh        # 启动后端（端口首次随机挑，会打印 http://127.0.0.1:100xx）
```

**Windows（PowerShell）**

```powershell
git clone <repo-url> ai-learn-english-chrome-extension; cd ai-learn-english-chrome-extension
.\scripts\setup.ps1     # 建 venv、装依赖、生成 .env（会提示粘 API Key）
.\scripts\dev.ps1       # 启动后端（端口首次随机挑，会打印 http://127.0.0.1:100xx）
```

两个脚本都是**幂等**的：重复跑只会补缺的东西，不会覆盖你已有的 `.env` 和虚拟环境。然后按 [第 6 节](#6-安装-chrome-插件) 装插件、[第 7 节](#7-生成第一个学习计划) 生成计划。

## 3. 拿一个方舟 API Key

1. 打开 <https://console.volcengine.com/ark>，用火山引擎账号登录（没有就注册，需实名）。
2. 左侧「API Key 管理」→「创建 API Key」→ 复制（只显示一次）。
3. 左侧「开通管理」里确认这两个模型可用（按量付费，个人学习用量很小）：
   - 文本：`deepseek-v4-1-flash-261017`
   - 音频：`doubao-seed-2-1-lite-260915`
4. 填进 `.env`：

```ini
VOCAB_LLM_API_KEY=你的key
```

或者跑 `./scripts/setup.sh`（Windows：`.\scripts\setup.ps1`）时按提示粘贴，脚本会写进去。

> 想换模型就改 `VOCAB_CHAT_MODEL` / `VOCAB_AUDIO_MODEL`，任何方舟上可用的模型 id 都行；音频模型必须支持音频输入（`input_audio`）。
> 可选：跑 `./.venv/bin/python scripts/create_agent.py` 创建 Managed Agents 教练（多轮教学决策），不创建也能用，只是决策退化为纯音频打分。
> 可选：跑 `./.venv/bin/python scripts/create_subtitle_agent.py` 创建字幕侦察 agent（主字幕源没有中英对照时去公开字幕站找），不创建也能用主字幕源。

## 4. macOS 分步安装

### 4.1 装工具

```bash
# Homebrew（已装可跳过）
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

brew install python@3.12 git ffmpeg
python3.12 -V      # 应输出 Python 3.12.x
ffmpeg -version | head -1
```

`ffmpeg` 只给字幕音频校准用。装完不在 `PATH` 里也没关系：后端会主动看 `/opt/homebrew/bin`、`/usr/local/bin`，最后退回 `imageio-ffmpeg` 自带的二进制。

> macOS 14 及更早的老机器，Homebrew 已经不给 ffmpeg 出预编译包，`brew install ffmpeg` 会变成源码编译（要 Xcode CLT，半小时起步）。这种情况直接用静态包：
>
> ```bash
> curl -L -o /tmp/ffmpeg https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/ffmpeg-darwin-arm64
> install -m 755 /tmp/ffmpeg /opt/homebrew/bin/ffmpeg
> ffmpeg -version | head -1
> ```

没有 Homebrew 也可以从 <https://www.python.org/downloads/macos/> 装 3.12 的 pkg。

### 4.2 拉代码

```bash
mkdir -p ~/git && cd ~/git
git clone <repo-url> ai-learn-english-chrome-extension
cd ai-learn-english-chrome-extension
```

### 4.3 一键准备

```bash
./scripts/setup.sh
```

它做五件事：找 Python 3.12 → 建 `.venv` → `pip install -r requirements.txt` → 从 `.env.example` 生成 `.env` → 检查 API Key（缺了就提示你粘）。看到「准备完成」即可。

只建环境不装依赖：`./scripts/setup.sh --no-install`。

准备完会打印一个 `本地端口：100xx`，它被写进 `~/.ai-english-coach/config.json`。端口是首次启动时在 10000-10049 里随机挑的空闲端口（避开 8000 这种大家都在抢的），之后一直复用；插件在 macOS / Windows 上都会自动扫描这段区间，所以**不用把这个端口填进插件**。想换：`./scripts/dev.sh 10020`，或删掉配置文件重新挑。

### 4.3.1 本地语音识别（可选，推荐）

字幕对齐默认用本地 faster-whisper，不消耗任何云端额度、不需要开通录音识别权限：

```bash
./.venv/bin/pip install faster-whisper
./.venv/bin/python -c "from app.subtitles import asr; print(asr.whisper_available(), asr.resolve_engine('auto'))"
# True whisper
```

第一次对齐会自动下载模型（`tiny.en` 约 75 MB）到 `~/.cache/huggingface/hub/`。装不上也不影响学习：把 `VOCAB_ASR_ENGINE` 设成 `ark` 就用现成的方舟音频模型分块转写，设成 `volc` 则需要单独开通 `volc.bigasr.auc_turbo`。

### 4.3.2 顺手把两个 agent 建好（可选）

`.env` 里已经有 API Key 的话，加上开关就能在准备环境时一起在方舟上注册 agent：

```bash
./scripts/setup.sh --with-agents          # 教练 + 字幕侦察，两个都建
./scripts/setup.sh --with-agent           # 只建教练
./scripts/setup.sh --with-subtitle-agent  # 只建字幕侦察
```

脚本是幂等的：`VOCAB_AGENT_ID` / `VOCAB_SUBTITLE_AGENT_ID` 已存在就跳过，不会重复建。建失败只 warn，不影响后端启动；想单独重跑：

```bash
./.venv/bin/python scripts/create_agent.py
./.venv/bin/python scripts/create_subtitle_agent.py
```

### 4.4 启动并验证

```bash
./scripts/dev.sh
```

`dev.sh` 会先杀掉占用这个端口的旧进程（改了代码但服务没重启是最常见的坑），再前台启动。另开一个终端：

```bash
PORT=$(./.venv/bin/python -m app.serve --print-port)
curl -s http://127.0.0.1:$PORT/health
open http://127.0.0.1:$PORT/docs
```

`/health` 返回 `{"status":"ok",...}` 就成了。

### 4.5 常驻（可选，推荐）

插件没法替你启动本地进程，所以把后端交给 launchd 常驻：

```bash
./scripts/service.sh install     # 安装 + 立即启动，写 ~/Library/LaunchAgents/com.aienglish.coach.plist
./scripts/service.sh status      # 状态 + 健康检查
./scripts/service.sh restart     # 改完代码重启
./scripts/service.sh stop        # 改代码前先停（KeepAlive 会把进程拉回来）
./scripts/service.sh uninstall   # 卸载
```

日志在 `/tmp/ai-coach.log`。

> 如果 `launchctl bootstrap` 报 `I/O error 5`，说明当前 shell 拿不到 GUI domain（常见于被托管的终端）。换到自己登录的图形终端跑一次 `service.sh install`，或用 `nohup ./.venv/bin/python -m app.serve > /tmp/ai-coach.log 2>&1 &` 顶一下。

### 4.6 Apple Silicon 注意

依赖都是纯 Python 或预编译 wheel，M1/M2/M3 不需要 Rosetta。若 `pip install` 报架构不匹配，删掉 `.venv` 重跑 `./scripts/setup.sh`，确保用的是 arm64 的 `python3.12`（`file $(which python3.12)` 应显示 `arm64`）。

## 5. Windows 分步安装

### 5.1 装工具

PowerShell（管理员）里用 winget，或去官网下安装包：

```powershell
winget install Python.Python.3.12
winget install Git.Git
winget install Google.Chrome
winget install Gyan.FFmpeg      # 字幕音频校准用，可选
```

装 Python 时**务必勾选 “Add python.exe to PATH”**。装完重开一个 PowerShell 验证：

```powershell
py -3.12 -V
git --version
```

### 5.2 允许本地脚本执行

Windows 默认禁止跑 `.ps1`。执行一次（当前用户，不需要管理员）：

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

### 5.3 拉代码

```powershell
mkdir $HOME\git
cd $HOME\git
git clone <repo-url> ai-learn-english-chrome-extension
cd ai-learn-english-chrome-extension
```

> 路径**不要带中文和空格**（例如别放「桌面\我的项目」）。Python 虚拟环境、uvicorn 与部分依赖在非 ASCII 路径下容易出奇怪问题。

### 5.4 一键准备

```powershell
.\scripts\setup.ps1
```

脚本会自动找 `py -3.12` / `python3.12` / `python`，建 `.venv`、装依赖、生成 `.env`、提示粘 API Key。想指定解释器：`.\scripts\setup.ps1 -Python "C:\Python312\python.exe"`。

`.env` 里有 Key 了，可以顺手建 agent（幂等，已建过就跳过）：

```powershell
.\scripts\setup.ps1 -WithAgents          # 教练 + 字幕侦察
.\scripts\setup.ps1 -WithAgent           # 只建教练
.\scripts\setup.ps1 -WithSubtitleAgent   # 只建字幕侦察
```

依赖装不动就换镜像：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### 5.5 启动并验证

```powershell
.\scripts\dev.ps1
```

`dev.ps1` 用 `Get-NetTCPConnection` 释放配置里的端口，再前台启动（首次会随机挑一个 10000 以上的空闲端口）。另开一个窗口：

```powershell
$port = .\.venv\Scripts\python.exe -m app.serve --print-port
curl.exe "http://127.0.0.1:$port/health"
start "http://127.0.0.1:$port/docs"
```

> 用 `curl.exe` 而不是 `curl`：PowerShell 5.1 里 `curl` 是 `Invoke-WebRequest` 的别名，参数不兼容。

首次启动 Windows 防火墙可能弹窗询问是否允许 Python 访问网络。服务只监听 `127.0.0.1`，点「取消」也不影响本机使用。

### 5.6 开机自启（可选）

```powershell
.\scripts\service.ps1 install     # 写进「启动」文件夹 + 立即在后台启动（隐藏窗口，不需要管理员）
.\scripts\service.ps1 status      # 端口、PID、健康检查
.\scripts\service.ps1 restart     # 改完代码重启
.\scripts\service.ps1 stop        # 停（改代码前用）
.\scripts\service.ps1 uninstall   # 取消自启
```

日志在 `%USERPROFILE%\.ai-english-coach\server.log`。想要「崩溃自动拉起」就再配任务计划程序（触发器=登录时，操作=上面 install 里的 `pythonw -m app.serve`，勾选「失败后每 1 分钟重启」）。

### 5.7 Windows 常见的三个坑

| 现象 | 原因 / 处理 |
|---|---|
| `无法加载文件 ... 因为在此系统上禁止运行脚本` | 没做 5.2，跑一次 `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| `py` 不认识 | Python 安装时没勾 PATH；重装或改用 `python`（脚本会自动尝试） |
| 中文乱码 / `.env` 读不到第一行 | 用 PowerShell 手写 `.env` 时带了 BOM；用 `setup.ps1` 生成，或另存为「UTF-8 无 BOM」 |

## 6. 安装浏览器插件（Chrome / Edge）

两个浏览器是同一套扩展代码，装法只差内置页地址：

**Chrome**

1. 地址栏打开 `chrome://extensions`，右上角打开「开发者模式」；
2. 点「加载已解压的扩展程序」，选择项目里的 `extension/` 目录（**不是**仓库根目录）；
3. 插件列表出现「AI 英语跟读教练」，点「详情」→「扩展程序选项」，看到「自动发现：http://127.0.0.1:100xx」就成了；
4. 打开爱奇艺影片播放页。

**Edge**

1. 地址栏打开 `edge://extensions`；
2. 左下角打开「开发人员模式」；
3. 点「加载解压缩的扩展」，选 `extension/` 目录；
4. 同一页点「扩展选项」，等它自动扫描出后端地址（默认就够，不用手填）；
5. 打开爱奇艺影片播放页。

> 端口不用手填：后端首次启动会在 10000-10049 里随机挑一个空闲端口，插件启动时扫这段区间、核对 `/health` 里的 `service` 字段，找到就连上。手填了地址就固定用它（选项页清空输入框保存 = 回到自动发现）。
> Edge 的 `chrome.tabCapture` / `chrome.offscreen` 在 109+ 上都支持，字幕音频校准照常跑；老版本 Edge 缺 offscreen 时会静默跳过校准，不影响正常学习。
> 改了 `extension/` 里的代码，要回扩展管理页点一次刷新按钮，再刷新播放页——content script 不会热更新。

## 7. 生成第一个学习计划

后端起来、插件装好后，先生成一部片的计划（只需做一次）：

```bash
curl -X POST http://127.0.0.1:$PORT/plans/generate \
  -H "Content-Type: application/json" \
  -d '{"movie":"疯狂动物城","every_minutes":2,"enrich":true}'
```

Windows PowerShell 用 `curl.exe`：

```powershell
curl.exe -X POST "http://127.0.0.1:$port/plans/generate" `
  -H "Content-Type: application/json" `
  -d '{\"movie\":\"疯狂动物城\",\"every_minutes\":2,\"enrich\":true}'
```

也可以打开 `http://127.0.0.1:<端口>/docs`，在 `POST /plans/generate` 上点「Try it out」填参数，更省事。

- `every_minutes: 2` 表示每 2 分钟一句，句数由片长决定（100 分钟约 45–50 句）；
- 想固定句数用 `"count": 12`；
- 约 60–90 秒返回，`plan_id` 记不记都行，插件会自己找。

没计划也能直接看片：插件打开播放页时若找不到计划，会按你的学习画像自动生成；已学过的句子会被排除。

## 8. 每天怎么用

1. 打开爱奇艺，播放那部片（片名要和生成计划时一致）；
2. 面板停在右侧，光球慢慢转，正常看电影；
3. 播到准备好的那句台词，**电影把这句原声放完**，在句尾自动暂停，面板展开；
4. 跟着做：听英文 → 听中文 → 「请跟读」→ 自动录音 → 自动出分；
5. 没过会再给你一遍（最多两遍），过了面板收起，**跳回这句句首把原声再放一遍**，然后继续看电影；
6. 收起后右侧留一个「英」悬浮球，点它可随时展开。

不需要鼠标点击任何按钮，全程靠语音提示。想跳过某句，点卡片上的「跳过」。

## 9. 验证清单

| 检查 | 命令 / 操作 | 期望 |
|---|---|---|
| 依赖装好 | `.venv/bin/python -V`（Win：`.\.venv\Scripts\python.exe -V`） | `Python 3.12.x` |
| 键读到了 | `curl -s http://127.0.0.1:$(./.venv/bin/python -m app.serve --print-port)/health` | `status: ok`、`service: ai-english-coach`，模型名正确 |
| 数据库在 | `ls data/vocab.db` | 文件存在 |
| 计划生成了 | `curl -s "http://127.0.0.1:<端口>/plans?limit=5"` | 有 `plan_id` |
| 插件在线 | 播放页按 F12 → Console → `__coachDebug()` | `videos: 1`、`items > 0` |
| 端到端 | `python scripts/e2e_extension.py --movie 疯狂动物城` | 全部 PASS（需先 `pip install playwright && playwright install chromium`） |

## 10. 升级与卸载

**升级**

```bash
cd ai-learn-english-chrome-extension
git pull
./scripts/setup.sh                 # 依赖有变化时补装（幂等）
./scripts/service.sh restart       # 或 Ctrl+C 后 ./scripts/dev.sh
```

Windows：

```powershell
git pull
.\scripts\setup.ps1
# 关掉 dev.ps1 的窗口，重新 .\scripts\dev.ps1
```

数据库结构变更由 `ensure_sqlite_columns()` 自动补列，不需要手工迁移；但**降级**版本可能不兼容，建议升级前备份 `data/vocab.db`。

**卸载**

```bash
./scripts/service.sh uninstall     # macOS 先停掉常驻
rm -rf ai-learn-english-chrome-extension             # 代码、venv、数据库、字幕一起删
```

Windows：删掉项目文件夹，再到 `shell:startup` 里删掉快捷方式（如果配过自启）。插件在 `chrome://extensions` 里「移除」。

## 11. 常见问题

| 问题 | 先看这里 |
|---|---|
| 面板不出现、不暂停 | [troubleshooting.md#面板不出现--不暂停](troubleshooting.md#面板不出现--不暂停) |
| 暂停点偏早/偏晚 | [troubleshooting.md#暂停点偏早偏晚](troubleshooting.md#暂停点偏早偏晚) |
| 评分要几十秒 | [troubleshooting.md#评分很慢几十秒](troubleshooting.md#评分很慢几十秒) |
| 没声音（TTS） | [troubleshooting.md#tts-没声音](troubleshooting.md#tts-没声音) |
| 片名识别成「爱奇艺」 | [troubleshooting.md#识别到的片名是爱奇艺正版视频](troubleshooting.md#识别到的片名是爱奇艺正版视频) |
| 端口被占 / 改端口 | [configuration.md#端口](configuration.md#端口) |
| 想清空学习进度 | [configuration.md#数据与清理](configuration.md#数据与清理) |
| 字幕对不上画面 / 校准没生效 | [troubleshooting.md#字幕对不上画面](troubleshooting.md#字幕对不上画面) |

还搞不定就开 Issue，带上 `/health` 输出与 `__coachDebug()` 的返回。
