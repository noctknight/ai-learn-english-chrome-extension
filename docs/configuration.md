# 配置

所有后端配置从 `.env` 读取，前缀统一 `VOCAB_`。模板见 `.env.example`。

```bash
cp .env.example .env
```

## 变量表

| 变量 | 默认值 | 说明 |
|---|---|---|
| `VOCAB_DATABASE_URL` | `sqlite:///./data/vocab.db` | SQLAlchemy 连接串，默认 SQLite |
| `VOCAB_DATA_DIR` | `./data` | 运行时数据目录（事件流水等） |
| `VOCAB_LLM_BASE_URL` | `https://ark.cn-beijing.volces.com/api/v3` | 方舟 OpenAI 兼容入口 |
| `VOCAB_LLM_API_KEY` | 空 | **必填**，方舟 API Key |
| `VOCAB_LLM_TIMEOUT_SECONDS` | `120` | 单次文本请求超时 |
| `VOCAB_CHAT_MODEL` | `deepseek-v4-1-flash-261017` | 计划 ReAct、台词分析、主对话 |
| `VOCAB_AUDIO_MODEL` | `doubao-seed-2-1-lite-260915` | 跟读转写与发音判断（音频模态） |
| `VOCAB_AGENT_ID` | 空 | Managed Agents 教练 agent id；留空则跳过 MA 决策 |
| `VOCAB_AGENT_ENV_ID` | 空 | MA 会话必需的环境 id（云沙箱） |
| `VOCAB_AGENT_TIMEOUT_SECONDS` | `45` | 单轮 MA 超时（含沙箱冷启动） |
| `VOCAB_SUBTITLE_AGENT_ID` | 空 | 字幕侦察 Agent id；留空则不启用字幕兜底 |
| `VOCAB_SUBTITLE_AGENT_ENV_ID` | 空 | 字幕侦察 Agent 的云沙箱，通常复用教练 agent 的环境 |
| `VOCAB_SUBTITLE_AGENT_TIMEOUT_SECONDS` | `210` | 字幕侦察单轮超时：它要真的翻网站，比教练慢 |
| `VOCAB_PASS_SCORE` | `70` | 通过线（0–100） |
| `VOCAB_SUBTITLE_API_BASE` | `https://api.thesubtitledb.org` | 字幕公开 API |
| `VOCAB_SUBTITLE_DIR` | `./subtitles` | 字幕缓存目录 |
| `VOCAB_WORKER_ENABLED` | `true` | 学习事件异步落盘到 `data/events/` |
| `VOCAB_APP_VERSION` | `0.8.0` | 后端版本，`/version` 与 OpenAPI 的 `version` 都用它 |
| `VOCAB_MIN_EXTENSION_VERSION` | `0.4.0` | 插件低于它直接被拦（接口不兼容时的硬闸） |
| `VOCAB_RECOMMENDED_EXTENSION_VERSION` | `0.8.0` | 插件低于它只软提示可更新；**必须等于 `extension/manifest.json` 的 `version`**，有单测盯着 |
| `VOCAB_ASR_ENGINE` | `auto` | 对齐用的语音识别引擎：`whisper`（本地，首选）/ `ark`（方舟音频模型分块）/ `volc`（火山录音识别）；`auto` 按可用性依次挑 |
| `VOCAB_WHISPER_MODEL` | `tiny.en` | faster-whisper 模型；对齐只求词对得上，`tiny.en` 比 `small.en` 快一倍，要更准可换 `base.en` / `small.en` |
| `VOCAB_WHISPER_DEVICE` / `VOCAB_WHISPER_COMPUTE_TYPE` / `VOCAB_WHISPER_BEAM_SIZE` | `auto` / `int8` / `1` | 设备不可用会自动退回 CPU |
| `VOCAB_ARK_ASR_CHUNK_SECONDS` / `VOCAB_ARK_ASR_MAX_CHUNKS` | `20` / `24` | 方舟分块转写的块长与块数上限 |
| `VOCAB_FFMPEG_PATH` | 空 | 指定 ffmpeg；留空则按 PATH → `/opt/homebrew/bin` `/usr/local/bin` → `imageio-ffmpeg` 自带二进制（launchd 启动的进程没有 shell 的 PATH，所以会主动探这两个目录） |
| `VOCAB_SPEECH_BASE_URL` | `https://openspeech.bytedance.com` | 录音文件极速识别服务域名 |
| `VOCAB_SPEECH_API_KEY` | 空 | 新版控制台 App Key（只有 `volc` 引擎用）；留空不影响 whisper / ark |
| `VOCAB_SPEECH_APP_ID` / `VOCAB_SPEECH_ACCESS_KEY` | 空 | 旧版控制台的两个头，与 App Key 二选一 |
| `VOCAB_SPEECH_RESOURCE_ID` | `volc.bigasr.auc_turbo` | 极速识别资源 id |
| `VOCAB_SPEECH_TIMEOUT_SECONDS` | `180` | 单次识别超时 |
| `VOCAB_ALIGN_MIN_ANCHORS` | `12` | 锚点少于该数拒绝改写时间轴 |
| `VOCAB_ALIGN_GOOD_CONFIDENCE` | `0.8` | 「校准成功」的置信度阈值 |
| `VOCAB_PORT` | 空 | 只改这一次启动用的端口（不写配置）；被占用直接报错，不偷偷换 |
| `VOCAB_PORT_BAND` | `10000-10049` | 可挑选的端口区间，用于避开公司/其它服务的端口冲突；插件里 `PORT_BAND` 要同步改 |
| `VOCAB_CONFIG_DIR` | `~/.ai-english-coach` | 运行时配置文件所在目录（测试/多实例时指向别处） |
| `VOCAB_TTS_MODEL` / `VOCAB_TTS_VOICE` / `VOCAB_TTS_FORMAT` | `doubao-seed-tts` / `zh_female_vv_uranus_bigtts` / `mp3` | 预留字段；当前账号 `/audio/speech` 不可用，实际 TTS 在插件里用浏览器语音合成 |

### 校准记录（字幕偏移）

字幕对齐量出来的结果不重复算：按「归一化后的播放页地址 + 模型」存进 `alignment_records` 表。

| 列 | 内容 |
|---|---|
| `video_url` / `video_key` | 爱奇艺播放页原地址 / 去掉 query、hash 后的键（`?vfrm=...` 这类跟踪参数每次不同，不参与判断） |
| `engine` / `model` | 实际用的引擎与模型文件，如 `whisper` / `whisper:tiny.en`、`ark` / `ark:doubao-seed-2-1-lite-260915` |
| `base_srt` / `aligned_srt` | 对齐前 / 后的字幕；重算一律从 base 出发，不会叠两遍 |
| `pieces_json` | 分段仿射参数 `[(lo, hi, slope, intercept)]`，offset 就在 intercept 里 |
| `original_items_json` | 每个计划对齐前的 `plan_items` 时间，按 `plan_id` 分开存，用于恢复 / 跨计划复用 |
| `applied_count` | 之后被复用了多少次 |

换了 `VOCAB_WHISPER_MODEL`（`tiny.en` → `base.en`）或换了引擎，`model` 就变了，等于自动作废、下次重新量。想手动重来：插件控制台 `__coachRecalibrate()`，或 `POST /subtitles/alignment/reset`。

## 模型分工

| 用途 | 模型 | 备注 |
|---|---|---|
| 计划 ReAct、单句难度、台词分析 | `VOCAB_CHAT_MODEL` | 文本，`/chat/completions` |
| 跟读转写、发音/释义/完整性 | `VOCAB_AUDIO_MODEL` | 音频，`/chat/completions` + `input_audio`，调用时 `thinking: disabled` 提速 |
| 教学决策 | 方舟 Managed Agents | `POST /agents`、`/sessions`、`/events` |
| 朗读 | 浏览器 `speechSynthesis` | 音色取决于系统 voice |

## Managed Agents（可选）

项目用两个 MA agent，都跑在方舟的云沙箱里：

| Agent | 脚本 | 干什么 |
|---|---|---|
| `movie-english-coach` | `scripts/create_agent.py` | 跟读评分后决定「补词 / 再来一遍 / 过关」，并给一句鼓励 |
| `subtitle-scout` | `scripts/create_subtitle_agent.py` | 主字幕源没有中英对照时，去公开字幕站找候选直链 |

```bash
./.venv/bin/python scripts/create_agent.py            # 教练 agent（幂等，已存在就跳过）
./.venv/bin/python scripts/create_subtitle_agent.py   # 字幕侦察 agent
./scripts/setup.sh --with-agents                      # 装环境时顺手把两个 agent 都建好
./.venv/bin/python scripts/create_agent.py --show     # 查看当前 agent / env
```

创建后重启后端让新的 `VOCAB_*AGENT_ID` 生效。两个都留空也能用：教练缺席时退回纯音频打分，字幕侦察缺席时只用主字幕源。

字幕侦察 agent 的 system prompt 就在 `app/subtitles/scout.py` 里，改完用 `--force` 重建，或者直接调 `POST /agents/{id}`（带 `version`）升版本。

## 运行时配置（隐藏目录）

`.env` 管「怎么跑」（模型、Key），用户主目录下的 `config.json` 管「跑在哪儿」。首次启动自动生成，之后一直复用：

- macOS / Linux：`~/.ai-english-coach/config.json`
- Windows：`%USERPROFILE%\.ai-english-coach\config.json`

```json
{
  "app": "ai-english-coach",
  "host": "127.0.0.1",
  "port": 10023,
  "api_base": "http://127.0.0.1:10023",
  "port_band": [10000, 10049],
  "port_source": "picked",
  "created_at": "2026-12-09T12:00:00+08:00",
  "updated_at": "2026-12-09T12:00:00+08:00",
  "version": 1
}
```

| 字段 | 说明 |
|---|---|
| `port` / `api_base` | 实际监听端口与插件应使用的基地址 |
| `port_source` | `picked`（自动挑的）/ `explicit`（`--port` 或 `VOCAB_PORT` 指定的） |
| `port_band` | 挑端口时用的区间快照 |
| `created_at` / `updated_at` | 便于排查「这台机器什么时候配的」 |

写盘是原子操作（写 `.tmp` 再 `os.replace`），目录 `0700`、文件 `0600`。端口只写一次、之后只读，除非你显式换端口。

端口不是写死的 8000，是因为 8000 太容易被别的服务占；随机落在 10000-10049 里，插件并行扫这 50 个端口就能自己找到后端，用户什么都不用填。想换：

```bash
./.venv/bin/python -m app.serve --print-port    # 打印当前端口（没有就挑一个并保存）
./scripts/dev.sh 10020                           # 换端口（写回配置）
rm ~/.ai-english-coach/config.json               # 删配置，下次重新随机
```

## 后端常驻（macOS launchd）

```bash
./scripts/service.sh install     # 安装并启动，写入 ~/Library/LaunchAgents/com.aienglish.coach.plist
./scripts/service.sh status      # 状态 + /health
./scripts/service.sh restart     # 改完代码重启
./scripts/service.sh stop        # 改代码前先停，避免 KeepAlive 拉回旧进程
./scripts/service.sh uninstall   # 卸载
```

日志：`/tmp/ai-coach.log`。

> 某些环境（尤其是被托管/沙箱化的 shell）里 `launchctl bootstrap` 会报 `I/O error 5`，因为当前会话拿不到 GUI domain。`service.sh` 会自动退回 `launchctl load -w`（同一个 plist，同样开机自启），所以照常 `install` 就行；实在不行再手动前台启动：`nohup ./.venv/bin/python -m app.serve &`。

## 后端常驻（Windows）

```powershell
.\scripts\service.ps1 install     # 写 VBS 到「启动」文件夹（隐藏窗口 pythonw -m app.serve）+ 立即启动
.\scripts\service.ps1 status      # 配置端口、PID、/health
.\scripts\service.ps1 restart     # 改完代码重启
.\scripts\service.ps1 stop        # 改代码前先停
.\scripts\service.ps1 uninstall   # 取消自启（保留配置与数据）
```

日志：`%USERPROFILE%\.ai-english-coach\server.log`。不需要管理员权限，也不写注册表。

## 端口

端口由 `app/serve.py` 在绑定之前决定，顺序是：

1. 命令行 `--port`（`dev.sh 10020` / `dev.ps1 -Port 10020`）——优先级最高，被占用直接报错退出；
2. 环境变量 `VOCAB_PORT`——同上，只影响这一次；
3. `config.json` 里已保存的 `port`——绝大多数情况走这里；
4. 都没有就在 `VOCAB_PORT_BAND`（默认 `10000-10049`）里随机挑一个能 bind 的，写进配置。

`--print-port` 是**只读**的：配置里已有端口就原样打印，绝不因为「端口正被自己占着」而换一个。真启动时如果发现配置端口上已经跑着本项目的后端，会直接报「已经有本项目的后端在跑」并退出（避免第二次启动把好好的服务顶掉）；只有端口被**别的程序**占用时才换个新端口并写回配置。

所以正常情况下你不需要关心端口。要让插件知道新端口，只有两种情形需要动手：

- 手填过 API 地址（`chrome.storage.sync.apiBase` + `apiManual`）→ 去选项页点「自动检测」或清空后保存，回到自动发现；
- 改了 `VOCAB_PORT_BAND` → 同时改 `extension/background.js` 顶部的 `PORT_BAND`（两处必须一致）。

## 插件选项

`chrome://extensions` → 插件详情 → 扩展程序选项：

- **API 地址**：默认留空 = 自动发现（在 10000-10049 里扫 `/health`，只认 `service: ai-english-coach`）。手填就固定用它；清空再保存 = 回到自动发现。
- **学习者档案**：昵称、年龄、英语水平（入门 / 初级 / 中级 / 进阶）。列表里可以设为当前、编辑、删除；当前档案存在 `chrome.storage.local.profileId`，之后每次 API 请求都会带 `X-Profile-Id`。

一台机器要多个小朋友用时：每人建一份档案，插件面板顶部会显示当前昵称，点它就能切换（切换后重新拉该档案的下一句计划）。

> 档案存在后端库里（`users` 表），所以换浏览器 / 重装插件只要还连同一个后端，档案还在，只需重新选一次当前使用者。

## 接口里的 `X-Profile-Id`

- 插件自动带；curl 调试计划 / 学习接口时手动带上：
  ```bash
  PORT=$(./.venv/bin/python -m app.serve --print-port)
  curl -s -H "X-Profile-Id: 1" "http://127.0.0.1:$PORT/plans/next?title=疯狂动物城"
  ```
- 不带这个头 = 只看 `user_id IS NULL` 的数据，适合 CLI 和老脚本，不会串到某个孩子的记录里。
- 带了不存在的 id 会 404，提示去设置页重新选。

## 数据与清理

- 数据库：`data/vocab.db`（`.gitignore`，不入库）
- 事件流水：`data/events/*.jsonl`
- 字幕缓存：`subtitles/*.srt`

重置学习进度（保留计划与释义缓存）：

```bash
sqlite3 data/vocab.db "DELETE FROM learning_memories; DELETE FROM study_events; DELETE FROM study_sessions; \
UPDATE plan_items SET attempts=0, best_score=0, done=0; UPDATE learning_plans SET status='ready';"
```
