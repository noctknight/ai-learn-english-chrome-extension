# AI学习API

面向"看电影学英语"的本地化学习平台：ReAct Agent 自动找片、下载合法字幕、生成跟读计划；Chrome 插件在爱奇艺播放到学习点时自动暂停，让用户跟读英文并口述中文意思，音频模型评分后记录学习时长与分数，供后续复习。

## 架构

```
Chrome 插件 (extension/)          FastAPI (app/)                本地存储
┌────────────────────┐   HTTP   ┌──────────────────────┐   ┌──────────────────┐
│ 爱奇艺页面注入      │ ───────> │ /plans/generate      │   │ SQLite            │
│ 时间轴触发暂停      │          │  ReAct Agent          │──>│ data/vocab.db     │
│ 录音(PCM→WAV)      │          │  ├ 搜片/下字幕/选句    │   │ data/events/*.jsonl│
│ 表达卡片+评分展示   │ <─────── │ /plans/{id}/start     │   │ self-host worker  │
└────────────────────┘          │ /sessions/{id}/attempt│   └──────────────────┘
                                │  audio模型评分 → worker│
                                └──────────────────────┘
```

## 双模型分工

| 用途 | 模型 | 位置 |
|---|---|---|
| 计划规划 ReAct、台词分析、主对话 | `deepseek-v4-1-flash-261017` | `VOCAB_CHAT_MODEL` |
| 跟读录音转写、发音与中文释义判断 | `doubao-seed-2-1-lite-260915` | `VOCAB_AUDIO_MODEL` |
| 中文释义语音合成 | `doubao-seed-tts` | `VOCAB_TTS_MODEL` |

均为火山引擎方舟 OpenAI 兼容接口，`VOCAB_LLM_BASE_URL=https://ark.cn-beijing.volces.com/api/v3`。

## 快速开始

```bash
cd ~/git/ai-learning-api
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # 填入方舟 API Key
./scripts/dev.sh        # 自动释放 8000 端口并启动
```

接口文档：<http://127.0.0.1:8000/docs>。`scripts/dev.sh` 会先杀掉占用端口的旧进程，避免改了代码但旧服务还在跑。

### 1. 生成学习计划

```bash
# 按时间均匀覆盖全片：每 2 分钟一句（片长决定句数，100 分钟的片子约 45-50 句）
curl -X POST http://127.0.0.1:8000/plans/generate \
  -H "Content-Type: application/json" \
  -d '{"movie":"疯狂动物城","every_minutes":2,"enrich":true}'

# 或者固定句数
curl -X POST http://127.0.0.1:8000/plans/generate \
  -H "Content-Type: application/json" \
  -d '{"movie":"疯狂动物城","count":12,"enrich":true}'
```

Agent 会自动：搜索影片 → 从 The Subtitle Database 公开 API 下载 SRT（仅语言学习用途）→ 按时间段分桶选句 → 为每句生成重点词。`every_minutes` 模式下实测 47 个时间段、约 80 秒出 40 句。

### 2. 安装 Chrome 插件

1. 打开 `chrome://extensions`，开启"开发者模式"
2. "加载已解压的扩展程序" → 选择 `extension/` 目录
3. 在插件设置里确认 API 地址（默认 `http://127.0.0.1:8000`）
4. 打开爱奇艺对应影片播放页，右下角出现"跟读教练"状态条

播放到计划句子的时间点时自动暂停，右侧面板显示英文（重点词高亮）、中文与重点词；点"开始跟读"朗读英文并说出中文意思，再点"停止并提交"即可看到发音与释义反馈，通过后自动继续播放。

面板占满视频右侧的空白区域（视频铺满时覆盖右侧 35%），依次是：当前句、跟读按钮与评分、**下一步**（接下来 4 句的时间点与台词）、**学习记录**（最近 6 次交互的日期、句子与分数）。

### 3. 查看学习记录

```bash
curl http://127.0.0.1:8000/worker/status     # worker 队列与处理数
cat data/events/$(date +%F).jsonl            # 逐条学习事件
```

## 主要接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/plans/generate` | ReAct Agent 生成学习计划 |
| GET | `/plans/match?title=` | 插件按片名匹配计划（支持中英文别名与站点长标题） |
| GET | `/plans/next?title=` | 打开影片时调用：读画像，未学完续学，学完按能力新建 |
| GET | `/plans/{id}` | 计划详情与句子 |
| POST | `/plans/{id}/start` | 开始会话，返回全部句子与进度 |
| POST | `/sessions/{id}/attempt` | 上传跟读录音，评分并记录 |
| POST | `/sessions/{id}/end` | 结束会话，汇总时长与得分 |
| GET | `/learning/profile` | 当前水平：均分、通过率、目标词数、建议间隔 |
| GET | `/learning/today` | 今日跟读句数与均分 |
| GET | `/learning/history` | 最近交互记录，供面板展示 |
| GET | `/worker/status` | worker 状态 |
| POST | `/analysis/line` | 单句台词切词（API1） |
| POST | `/learning/speech` | 语音评估 + 错误时 TTS 释义（API2） |
| POST | `/users/{id}/learning/records` | 对错归因到重点词（API3） |

## 自适应学习

每次在浏览器打开影片，插件先调 `/plans/next`：

1. `build_profile()` 读最近 300 条跟读事件，算出平均分、通过率、近 20 次趋势、平均耗时，落到四档水平（入门 3-8 词 / 初级 4-9 / 进阶 5-11 / 熟练 7-14），同时给出建议间隔（3.0 / 2.5 / 2.0 / 1.5 分钟）。趋势 +8 分上调一档，-8 分下调一档。
2. 这部片还有没学完的句子 → `resume`，直接接着学，不打断进度。
3. 已学完（或 `force_new=true`）→ `new`：排除学过的句子，按当前水平的词长区间重新分桶选句，并把上次没通过（<60 分）的句子按 15% 配额放回复习，复习项与新句按最小间隔去重。
4. 全片都学完 → `exhausted`，提示换片或复习。

面板顶部会显示当前档位、目标词数和本轮说明。

## 数据模型

- `learning_plans` / `plan_items`：计划与句子（时间轴、中英、重点词、最好成绩、是否完成）
- `study_sessions` / `study_events`：观看会话与每次跟读事件（分数、耗时、识别文本）
- `words` / `user_word_states` / `review_logs`：词级 SRS 记忆调度

## self-host worker

`app/worker/local_worker.py` 在本机启动单后台线程消费队列：结构化事件写 SQLite，同时追加 `data/events/YYYY-MM-DD.jsonl`，不依赖任何云服务。可用 `VOCAB_WORKER_ENABLED=false` 关闭。

## 字幕合规

只下载字幕文本（SRT），不含任何影片视频；来源为公开 API，仅用于个人语言学习，不重新分发。已入库的 `subtitles/zootopia_2016_bilingual.srt` 附来源说明。

## 端到端自测（插件）

不用真打开爱奇艺也能验证整条链路：脚本用 Playwright 起一个假影片页面（可 seek 的静音音轨），加载 `extension/`，依次校验片名匹配、到点暂停、卡片展示、录音、上传评分。

```bash
pip install playwright && playwright install chromium   # 仅首次
python scripts/e2e_extension.py --plan-id 1
```

最近一次结果：5/5 通过，截图输出到 `data/e2e_extension.png`。

## 已知限制

- 音频模型单次评分约 30-45 秒，插件显示"评分中…"期间请勿切走页面。
- 中文字幕若为繁体（字幕源 cht 版本），卡片直接显示原文，后续可加简繁转换。
- 真实爱奇艺页面的片名与 `<video>` 选择器按 `h1`/`og:title`/`video` 兜底，若遇到播放器在 iframe 内需再适配。

## 测试

```bash
python -m pytest tests/ -v
```
