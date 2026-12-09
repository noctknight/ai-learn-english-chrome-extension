# Movie English Coach · 看电影学英语

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Chrome MV3](https://img.shields.io/badge/Chrome-Manifest%20V3-4285F4?logo=googlechrome&logoColor=white)](extension/manifest.json)
[![Tests](https://img.shields.io/badge/tests-pytest%20%2B%20Playwright-brightgreen)](tests)

**在爱奇艺看电影，播到准备好的那句台词时自动暂停，先学单词、再学整句，全程中文语音引导 + 跟读评分。**

面向小朋友入门英语的本地优先（local-first）工具：学习数据全部落在自己机器的 SQLite 里，模型调用走自己的火山引擎方舟 API Key，字幕只用于语言学习。

> ### ⚠️ 使用前请先读 [DISCLAIMER.md](DISCLAIMER.md)
>
> 本项目是**个人学习与技术研究**项目，家庭自用，不是商业产品；与爱奇艺、迪士尼、火山引擎 / 方舟、各字幕站**均无任何关联**，未获其授权或背书。
>
> 你下载、部署、运行本项目，即表示以下行为由**你本人**在你的设备与账号下实施：按片名抓取并下载第三方字幕；在爱奇艺播放页注入脚本、暂停 / 跳转 / 重放视频；用你自己的 API Key 把台词与跟读录音发送给方舟模型；在本机保存学习数据。
>
> 由此产生的责任由你自行承担：请确保你对影片有合法观看权限、字幕仅用于个人学习不再分发、并遵守平台用户协议与当地法律（含未成年人个人信息相关规定）。作者不参与、不知情、不负责，也不提供任何担保。**不接受请立即停止使用。**

![面板截图](docs/images/panel.png)

## 特性

- **自动排课**：给一个片名，ReAct Agent 自己搜片、找合法字幕、按时间轴均匀选句、给每句生成重点词与难度（CEFR / 雅思 / GRE）。
- **今天看多久由家长定**：每次进播放页先问一句「今天看多久（20 分钟 ~ 2 小时）」，到点自动暂停收尾；一次只看一段，比一口气看完整部更记得住。
- **按上次进度续播**：打开同一部片，进度条自动跳到上次没学完的那句，新画面新单词接着学；窗口外的句子不打断观影。
- **句尾暂停，不掐台词**：电影把这句原声完整放完，停在句尾再开始学；学完自动**跳回句首重放一遍**原声。
- **先词后句**：3 个重点词各自「示范 → 跟读 → 评分」，再整句跟读，最多两遍，通过即走。
- **无效跟读拦截**：录音太短、没声音、念了别的句子、只念半句——不记分、不占次数，直接提示重来。
- **语音优先的界面**：中文 TTS 引导全流程，不用读屏幕也知道下一步做什么。
- **贾维斯式光球**：四态动效（等待 / 运算 / 讲解 / 收听）一眼看出插件现在在干什么。
- **多学习者档案**：一台机器给多个小朋友各建一份档案（昵称 / 年龄 / 英语水平自评），计划、学习记录、教练会话各自隔离；第一次打开强制建档，选错人随时在设置页切换。
- **学了会回来**：每句跟读完记一次记忆状态（FSRS-lite），到期的句子下次自动标「复习」再出现——不是学完就再也不见。
- **到点给小结**：今天这一段的句子清单、分数、平均分，点一行就能重听；顺带告诉你几句到期该复习。
- **家长周报**：近 7 / 14 / 30 天的时长、句数、均分、每天明细、常错的重点词，外加**按记忆曲线算出来的下周复习计划**（每天几句复习 + 几句新内容），可复制成 Markdown；「每天新句」在设置页的周报区块里就能改，不填就按最近学习速度自动算。
- **只有英文字幕也能学**：主字幕源没有中文字幕时退一步只用英文轨，中文释义由模型整批补齐（字幕按当前视频时长挑，两集连播的字幕不会配到单集上）。
- **字幕按声音自动校准**：插件用 `tabCapture` 录当前标签页的声音，后端做语音识别 + 序列对齐，把字幕（含学习句）的时间轴重写到真实画面；选错集时会识别出来并拒绝硬套，而不是越校越歪。识别引擎可换：本地 faster-whisper（默认，词级、不花额度）、方舟音频模型分块、火山录音识别。
- **校准过就不用再算**：量出来的偏移按「播放页地址 + 模型」存在本地库里（`alignment_records`），同一集第二次进来直接套用，不录音、不跑识别；换模型或换片会自然重新量，想强制重来一句话就行。
- **全本地**：SQLite + 本地 worker 落盘，无账号、无云同步、无埋点。

## 目录

- [工作原理](#工作原理)
- [快速开始](#快速开始)
- [使用流程](#使用流程)
- [配置](#配置)
- [API 概览](#api-概览)
- [项目结构](#项目结构)
- [测试](#测试)
- [文档](#文档)
- [已知限制](#已知限制)
- [路线图](#路线图)
- [贡献](#贡献)
- [许可与免责声明](#许可与免责声明)

## 工作原理

```
Chrome 插件 (extension/)            FastAPI (app/)                    本地存储
┌────────────────────┐   HTTP      ┌────────────────────────┐        ┌──────────────────┐
│ 爱奇艺页面注入       │ ─────────> │ /plans/next  ReAct 选句  │        │ SQLite           │
│ 时间轴触发暂停       │            │ /plans/{id}/start       │ ─────> │ data/vocab.db    │
│ 录音 PCM → WAV      │            │ /sessions/{id}/attempt  │        │ data/events/*.jsonl
│ 卡片 / 光球 / 评分   │ <───────── │  音频模型评分 → MA 决策  │        │ self-host worker │
└────────────────────┘            └────────────────────────┘        └──────────────────┘
```

一次学习循环：

1. 插件读到播放页片名（等画面真的出来再读，滤掉「爱奇艺 / 正版视频」这类站点标题），向后端要这部片的计划（有没学完的就续学）。
2. 视频播放到某句的 `end_ms + 0.35s`，暂停并展开面板。
3. 单词逐个示范 + 跟读 + 评分；然后整句示范（英文 → 中文）→ 跟读 → 评估。
4. 评分经音频模型转写打分，再交给 Managed Agents 教练决定「补词 / 再来一遍 / 过关」。
5. 面板收起，视频跳回这句句首重放原声，继续看电影。

细节见 [docs/architecture.md](docs/architecture.md)。

## 快速开始

继续安装即视为你已阅读并接受 [DISCLAIMER.md](DISCLAIMER.md)（个人使用、自担风险、作者免责）。

**环境要求**：macOS / Linux / Windows，Python 3.12，Chrome 或 Edge（任何 Chromium 内核浏览器都行），ffmpeg（字幕音频校准要用；没有会自动退回 `imageio-ffmpeg` 自带二进制）。

```bash
# macOS / Linux
git clone <your-fork-url> ai-learn-english-chrome-extension && cd ai-learn-english-chrome-extension
./scripts/setup.sh      # 建 venv、装依赖、生成 .env（会提示粘 API Key）
./scripts/dev.sh        # 释放占用的端口并启动（端口首次随机挑，见下）
```

```powershell
# Windows（PowerShell）
git clone <your-fork-url> ai-learn-english-chrome-extension; cd ai-learn-english-chrome-extension
.\scripts\setup.ps1
.\scripts\dev.ps1
```

**端口不是 8000**：首次启动会在 10000 以上随机挑一个当前空闲的端口，写进用户主目录下的隐藏配置文件（macOS/Linux：`~/.ai-english-coach/config.json`，Windows：`%USERPROFILE%\.ai-english-coach\config.json`），之后每次都用它；插件在 10000-10049 里自动扫描发现，不用手填。想看/改端口：

```bash
./.venv/bin/python -m app.serve --print-port   # 打印当前端口（没有就分配一个）
./scripts/dev.sh 10020                          # 临时换端口（会写回配置）
rm ~/.ai-english-coach/config.json              # 删掉配置，下次重新随机挑
```

两个 `setup` 脚本都是幂等的：重复跑只补缺的东西，不会覆盖已有的 `.env` 和虚拟环境。手动装也可以（`python3.12 -m venv .venv && pip install -r requirements.txt && cp .env.example .env`）。完整的分平台步骤见 **[docs/install.md](docs/install.md)**。

**字幕音频校准的依赖**（只影响「字幕对不上画面」时的自动校准，不装也能学）：

```bash
# ffmpeg：转码 + 静音切块都靠它
brew install ffmpeg                       # macOS（Homebrew）
winget install Gyan.FFmpeg                # Windows
sudo apt install ffmpeg                   # Debian / Ubuntu

# 本地语音识别（默认引擎，不需要任何云权限）
pip install faster-whisper                # 进项目的 .venv 里装
```

`faster-whisper` 第一次跑会下载模型，`tiny.en` 约 75 MB，缓存在 `~/.cache/huggingface/hub/models--Systran--faster-whisper-tiny.en`；之后离线可用。装不了也不想装：`VOCAB_ASR_ENGINE=ark` 用现成的方舟 Key，或者 `volc`（需要开通 `volc.bigasr.auc_turbo`）。

> 老版本 macOS（14 及更早）上 Homebrew 可能不给 ffmpeg 出 bottle，`brew install ffmpeg` 会变成源码编译（要 Xcode CLT，半小时起步）。这种机器直接下静态包更快：`curl -L -o /tmp/ffmpeg https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/ffmpeg-darwin-arm64 && install -m 755 /tmp/ffmpeg /opt/homebrew/bin/ffmpeg`。

健康检查与接口文档：

```bash
PORT=$(./.venv/bin/python -m app.serve --print-port)
curl -s http://127.0.0.1:$PORT/health
open http://127.0.0.1:$PORT/docs          # Windows: start http://127.0.0.1:$PORT/docs
```

安装插件：

1. 打开扩展管理页：Chrome 是 `chrome://extensions`，**Edge 是 `edge://extensions`**，开启「开发者模式」；
2. 「加载已解压的扩展程序」→ 选 `extension/` 目录（Edge 里叫「加载解压缩的扩展」）；
3. 插件选项页会自动扫描 10000-10049 找到后端；找不到就点「自动检测」，或手填 `http://127.0.0.1:<端口>`；
4. 打开爱奇艺对应影片播放页：插件先比对版本（后端 `/version` 的 `min_extension_version` 比插件 `manifest.version` 新就直接拦下并给更新入口），然后再弹「先认识一下」卡片，填昵称、年龄、英语水平（4 档自评）才能开始；
5. 之后右侧出现面板，标题旁是当前学习者的昵称，点它可切换 / 新建档案。

> 想让后端常驻（开机自启、崩溃自动拉起）：`./scripts/service.sh install`，详见 [docs/configuration.md](docs/configuration.md)。

**更新插件**（这个仓库是 `--load-extension` 加载的，没有商店自动更新）：

1. `git pull`；
2. 打开扩展管理页（Chrome `chrome://extensions` / Edge `edge://extensions`），点插件卡片上的刷新图标；
3. 回到播放页按 F5。

插件版本落后时面板会自己弹卡片说明这三步，并给一个「打开扩展管理页」按钮（`chrome://` 地址不能从网页 `<a>` 跳，只能由扩展 `chrome.tabs.create` 打开）。

生成第一部片的学习计划：

```bash
# 按时间均匀覆盖全片：每 2 分钟一句（片长决定句数，100 分钟约 45–50 句）
curl -X POST http://127.0.0.1:$PORT/plans/generate \
  -H "Content-Type: application/json" \
  -d '{"movie":"疯狂动物城","every_minutes":2,"enrich":true}'

# 或者固定句数
curl -X POST http://127.0.0.1:$PORT/plans/generate \
  -H "Content-Type: application/json" \
  -d '{"movie":"疯狂动物城","count":12,"enrich":true}'
```

## 使用流程

面板弹出后无需点击，自动开始：

| 步骤 | 插件行为 |
|---|---|
| 0 | 进播放页先弹「今天看多久」：确认学习者 + 选 20/30/45/60/90/120 分钟，进度条自动跳到上次学到的位置 |
| 1 | 「听我读一遍…」朗读英文标准发音 |
| 2 | 「再听中文意思…」朗读中文释义（优先用片方字幕口径） |
| 3 | 「请跟读，读完停一下」自动开录，检测到静音 1.4 秒自动停止（最长 20 秒） |
| 4 | 上传判分：没念完整 → 重播英文后自动重录（最多 3 次）；念完整 → 出分 |
| 5 | 卡片显示总分、等级、准确/流利/发音/语调四项、最多 3 条纠错、难度与语法点 |
| 6 | 通过后自动收起面板，跳回句首重放原声，继续看电影 |

面板收起后右侧边缘留一个圆形「英」悬浮球，点它展开回来；有句子在等你跟读时描边变黄。播放过程中面板上不显示倒计时，只有光球——四态分别是：

| 状态 | 动效 | 含义 |
|---|---|---|
| `idle` | 粒子极慢自转 + 外圈扫描弧 | 等待，你在看电影 |
| `thinking` | 粒子排成一圈顺时针流动（约 3.7s 一圈） | 大模型在算（读释义 / 匹配片名 / 评分） |
| `speaking` | 粒子随语音包络外鼓、脉冲环 | 插件在说话 |
| `listening` | 粒子沿双纽线跑成横 ∞，随麦克风音量伸缩 | 在听你说 |

![等待](docs/images/orb-idle.png)
![运算中](docs/images/orb-thinking.png)
![讲解中](docs/images/orb-speaking.png)
![在听你说](docs/images/orb-listening.png)

## 配置

所有变量前缀 `VOCAB_`，写在 `.env`（模板见 `.env.example`）。完整说明见 [docs/configuration.md](docs/configuration.md)。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `VOCAB_LLM_API_KEY` | 空 | 火山引擎方舟 API Key，**必填** |
| `VOCAB_LLM_BASE_URL` | `https://ark.cn-beijing.volces.com/api/v3` | OpenAI 兼容入口 |
| `VOCAB_CHAT_MODEL` | `deepseek-v4-1-flash-261017` | 计划规划、台词分析、主对话 |
| `VOCAB_AUDIO_MODEL` | `doubao-seed-2-1-lite-260915` | 跟读转写与发音判断 |
| `VOCAB_AGENT_ID` / `VOCAB_AGENT_ENV_ID` | 空 | Managed Agents 教练，留空则退回纯音频评分 |
| `VOCAB_PASS_SCORE` | `70` | 通过线（0–100） |
| `VOCAB_DATABASE_URL` | `sqlite:///./data/vocab.db` | 数据库 |
| `VOCAB_WORKER_ENABLED` | `true` | 学习事件异步落盘 |
| `VOCAB_ASR_ENGINE` | `auto` | 字幕对齐的识别引擎：`whisper`（本地）/ `ark`（方舟音频模型分块）/ `volc`（火山，需开通权限）；`auto` 按可用性挑 |
| `VOCAB_WHISPER_MODEL` | `tiny.en` | faster-whisper 模型文件；换成 `base.en` 会自动重算偏移（模型变了记录就不复用） |
| `VOCAB_FFMPEG_PATH` | 空 | 留空则自动找 PATH、`/opt/homebrew/bin`、`/usr/local/bin`，最后用 `imageio-ffmpeg` 自带二进制 |

模型分工：

| 用途 | 模型 / 组件 |
|---|---|
| 计划 ReAct、单句难度、台词分析 | `VOCAB_CHAT_MODEL`（文本） |
| 跟读转写、发音/释义/完整性判断 | `VOCAB_AUDIO_MODEL`（音频） |
| 「学完这句下一步干什么」的教学决策 | 方舟 Managed Agents（`scripts/create_agent.py` 创建） |
| 主字幕源没有中英对照时找字幕 | 方舟 Managed Agents（`scripts/create_subtitle_agent.py` 创建） |
| 英文发音、中文释义播报 | 浏览器 `speechSynthesis` |

> 方舟 `/audio/speech` 在当前账号下对所有 voice 返回 404，因此 TTS 改用浏览器原生语音合成：英文优先 `Samantha / Ava / Allison / Alex / Google US English`，中文优先 `Tingting / Meijia / Google 普通话`，缺 voice 时跳过不硬读。

## API 概览

完整清单与请求/响应示例见 [docs/api.md](docs/api.md)，交互式文档在 `/docs`。

| 方法 | 路径 | 用途 |
|---|---|---|
| `POST` | `/plans/generate` | 生成学习计划（ReAct：搜片 → 下字幕 → 选句 → 重点词） |
| `GET` | `/plans/next` | 打开影片时决定续学 / 新建 / 已学完，带 `resume_ms`（上次学到哪） |
| `GET` | `/plans/match` | 按片名匹配已有计划 |
| `POST` | `/plans/{id}/start` | 创建会话：`duration_minutes` 定今天这一段的时间窗，返回全部句子与窗口 |
| `POST` | `/sessions/{id}/window` | 「再看一会儿」：把今天的窗口往后延 |
| `GET` | `/plans/items/{id}/brief` | 单句学习要点（CEFR / 词汇 / 语法，带缓存） |
| `POST` | `/sessions/{id}/attempt` | 整句跟读评分（音频 base64） |
| `POST` | `/sessions/{id}/word` | 单词跟读评分 |
| `GET` | `/sessions/{id}/summary` | 到点收尾的「今天学了哪几句」（句子、分数，可重听） |
| `POST` | `/sessions/{id}/watched` | 报「今天陪着看了多久」，只看不结束也不丢时长 |
| `POST` | `/sessions/{id}/end` | 结束会话，返回本次统计 |
| `GET` | `/learning/profile` · `/learning/today` · `/learning/history` | 学习画像、今日进度、最近交互 |
| `POST` | `/analysis/line` · `/learning/speech` | 台词分析、语音评估（早期 API，仍可用） |
| `GET` `POST` | `/profiles` | 学习者档案列表 / 新建（第一个档案会自动认领历史计划） |
| `GET` `PATCH` `DELETE` | `/profiles/{id}` · `/profiles/{id}/progress` | 档案详情、修改、删除，以及单个档案的学习进度 |
| `GET` | `/profiles/{id}/report` | 家长周报：近 N 天明细 + 记忆曲线统计 + 下周复习计划 |
| `POST` | `/subtitles/align` | 上传标签页录音做 ASR 对齐；已有记录时可省掉音频 |
| `GET` | `/subtitles/alignment` | 查这一集量过没有（url + 模型），返回偏移 `pieces` / `offset_ms` |
| `GET` | `/subtitles/alignments` | 本地所有校准记录 |
| `POST` | `/subtitles/alignment/apply` · `/alignment/reset` | 只套用记录 / 丢掉记录并恢复原始时间轴 |
| `GET` | `/version` | 版本对齐：后端版本、插件最低 / 推荐版本 |
| `GET` | `/health` | 健康检查 |

所有业务接口都认 `X-Profile-Id` 请求头：带上就只看这个档案的数据，不带只看 `user_id IS NULL` 的老数据（CLI 用）。

## 项目结构

```
ai-learn-english-chrome-extension/
├── app/
│   ├── main.py            # FastAPI 入口、CORS、worker 生命周期
│   ├── config.py          # VOCAB_* 配置
│   ├── models.py          # SQLAlchemy 模型
│   ├── database.py        # 连接、建表、轻量迁移
│   ├── routers/           # plan / session / learning / words / reviews / ...
│   ├── agent/             # react.py 规划、ma.py 托管 Agent、coach.py 决策
│   ├── learning/          # levels.py 释义口径、profile.py 画像、validity.py 有效性
│   ├── subtitles/         # 字幕搜索 / 下载 / 解析 / scout.py 字幕侦察 / 中英合并
│   └── worker/            # self-host 事件落盘
├── extension/             # Chrome MV3：content.js 主逻辑、background.js 代理
├── scripts/               # setup / dev / service / create_agent / create_subtitle_agent / e2e（.sh 与 .ps1 双平台）
├── tests/                 # pytest：计划、会话、SRS、降级
├── docs/                  # 架构 / API / 插件 / 配置 / 数据模型 / 开发 / 排错
└── data/                  # SQLite 与运行时产物（不入库）
```

## 测试

```bash
# 单元 / 接口测试（模型调用全部 mock，不消耗额度）
pytest -q

# 插件端到端：Playwright 起假播放页，跑「首次建档 → 到点暂停 → 卡片 → 录音 → 评分 → 历史」
pip install playwright && playwright install chromium
python scripts/e2e_extension.py --movie 疯狂动物城
```

e2e 依赖本地后端在跑（`--api http://127.0.0.1:<端口>`；端口用 `python -m app.serve --print-port` 查）。它会现场建第一个档案，所以库要「没有档案、计划都没归属」才跑得通；写库后跑完记得清理：

```bash
sqlite3 data/vocab.db "DELETE FROM users; DELETE FROM learning_memories; DELETE FROM study_events; \
DELETE FROM study_sessions; UPDATE plan_items SET attempts=0, best_score=0, done=0; \
UPDATE learning_plans SET status='ready', user_id=NULL;"
```

## 文档

| 文档 | 内容 |
|---|---|
| [docs/install.md](docs/install.md) | 安装与使用：前置条件、方舟 Key、macOS / Windows 分步、日常流程、验证清单 |
| [docs/roadmap.md](docs/roadmap.md) | 路线图与 TODO：多站点、记忆曲线排课、工程债、验收标准 |
| [docs/architecture.md](docs/architecture.md) | 组件、数据流、一次学习循环的时序、Agent 分层 |
| [docs/api.md](docs/api.md) | 接口清单、请求响应、错误与降级 |
| [docs/extension.md](docs/extension.md) | 插件注入、暂停时机、录音 VAD、光球、片名识别、字幕校准 |
| [docs/configuration.md](docs/configuration.md) | 环境变量、模型、launchd 常驻、插件选项 |
| [docs/data-model.md](docs/data-model.md) | 表结构与字段含义 |
| [docs/development.md](docs/development.md) | 本地开发、调试开关、测试与提交约定 |
| [docs/troubleshooting.md](docs/troubleshooting.md) | 常见问题与已验证的坑 |

## 已知限制

- 目前只适配爱奇艺播放页（`*://*.iqiyi.com/*`），其他站点需要补 `matches` 与播放器适配。
- 暂停依赖字幕时间轴；片源版本与字幕不匹配时用面板上的「提前/延后 0.5s」手动校准，或等自动校准攒够样本。
- 音频评分单次约 2–3 秒（模型开了推理会更慢），评分期间别切走标签页。
- 方舟 Managed Agents 的 `user.message` 只收文本，音频理解仍走 `/chat/completions`。
- TTS 用浏览器语音合成，音色取决于系统装了哪些 voice。

## 路线图

六个里程碑，详细任务与验收标准见 **[docs/roadmap.md](docs/roadmap.md)**：

| 里程碑 | 内容 |
|---|---|
| M0 多学习者档案 | ✅ 已交付：昵称 / 年龄 / 水平自评，计划与记录按档案隔离，首次使用强制建档 |
| M0.5 今日时长与续播 | ✅ 已交付：进片先定 20 分钟 ~ 2 小时，窗口内教学、到点收尾，下次从断点续播 |
| M1 多站点 | 抽播放器适配器，支持腾讯视频 / B 站 / YouTube；DRM 平台明确不做 |
| M2 记忆曲线 | FSRS 管句子与单词复习，`/plans/next` 按 70/30 混入复习句，跨影片复用同一句 |
| M3 体验与工程债 | 家长周报、多孩子档案、离线模式；合并重复计划、拆 `content.js`、字幕不入库 |
| M4 分发 | GitHub Actions、Release 包、落地页 |

## 贡献

欢迎 Issue 与 PR。提交前请先看 [CONTRIBUTING.md](CONTRIBUTING.md)：跑通 `pytest -q` 与 `scripts/e2e_extension.py`，一个 PR 只做一件事，提交信息用祈使句说明「改了什么」。

## 许可与免责声明

代码以 [MIT License](LICENSE) 开源。完整的使用须知、行为归属与责任限制见 **[DISCLAIMER.md](DISCLAIMER.md)**，要点：

- **个人使用**：本项目是个人学习与技术研究项目，不提供任何服务、不收取费用、无可用性承诺；作者不参与你的实际使用行为。
- **行为归属**：抓取 / 下载字幕、在播放页操控视频、调用方舟大模型、采集学习数据，都是你本人在你的设备与账号下实施的行为。
- **版权**：字幕版权归片方与字幕制作者所有，仅限个人语言学习，不得再分发或商用；仓库不附带任何影片视频，也不内置受版权保护的完整字幕文件。
- **平台协议**：本项目不破解 DRM、不绕过付费墙与地域限制；请确认你的观看权限合法，并自行承担与平台用户协议相关的风险。
- **数据**：音频只转发给模型评分、不落盘；昵称、年龄、学习记录只存在本机。使用者为未成年人时，由监护人负责知情同意。
- **无担保**：按「现状」提供，模型输出可能出错、学习效果不作承诺；功能失效无修复义务；在适用法律允许范围内作者不承担使用后果。
- 语音评分与教学建议由模型生成，仅供学习参考，不构成专业教学意见。
