# AI学习API

面向英语电影学习场景的纯 API 子项目：从电影台词切分高价值词汇与句子，评估用户的英文复述与中文解释（错误时生成语音中文释义），把对错归因到重点词汇，并基于记忆衰减曲线安排复习（不认识的高频复习、认识的低频复习）。

## 目录结构

```
ai学习api/
├── app/
│   ├── main.py            # 应用入口，建表 + 播种
│   ├── config.py          # 环境变量配置（前缀 VOCAB_）
│   ├── database.py        # SQLAlchemy / SQLite
│   ├── models.py          # words / users / user_word_states / review_logs
│   ├── schemas.py         # Pydantic 模型
│   ├── srs.py             # 间隔重复 + 遗忘曲线调度
│   ├── llm.py             # 台词分析、语音评估、TTS
│   ├── seed.py            # 105 个高频词种子
│   └── routers/           # analysis / users / words / reviews / records / stats
├── scripts/import_words.py
├── tests/
├── data/                  # SQLite 数据库（首次启动自动生成）
├── requirements.txt
└── .env.example
```

## 快速开始

```bash
# 建议 Python 3.12（3.14 部分依赖无预编译包）
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env   # 填入方舟 API Key、模型与 TTS 配置
uvicorn app.main:app --reload --port 8000
# 交互式文档：http://127.0.0.1:8000/docs
```

## 三个核心 API

### API1：台词分析 `POST /analysis/line`

输入当前电影台词（可为空），大模型切分出最有学习价值的词汇和句子。

```bash
curl -X POST http://127.0.0.1:8000/analysis/line \
  -H "Content-Type: application/json" \
  -d '{"line":"I am going to make him an offer he cannot refuse."}'
# -> {"words":[{"word":"offer","pos":"n.","meaning":"提议","difficulty":2,"reason":"..."} ...],
#     "sentences":[{"text":"make him an offer","note":"双宾语结构"}]}
```

### API2：语音评估与 TTS 释义 `POST /learning/speech`

上传一条录音（用户先复述英文、再口头给中文解释），返回发音与释义两组判断；**中文释义错误时，调用方舟 TTS 生成语音中文释义**（base64 返回），释义正确时该字段为 null。

```bash
curl -X POST http://127.0.0.1:8000/learning/speech \
  -F "target_text=offer" \
  -F "audio=@read.wav"
```

### API3：对错归因记录 `POST /users/{id}/learning/records`

把本次学习的对错归因到重点词汇，逐词写复习日志并推进 SRS 调度；词表中不存在的词自动入库。

```bash
curl -X POST http://127.0.0.1:8000/users/1/learning/records \
  -H "Content-Type: application/json" \
  -d '{"source_line":"...","targets":[{"word":"offer","correct":true},{"word":"refuse","correct":false}]}'
```

## 其他接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/users` | 创建/获取用户（按 external_id 幂等） |
| GET | `/words` | 词表浏览，按 rank（常见度）升序 |
| GET | `/users/{id}/reviews/due` | 到期复习队列 |
| GET | `/users/{id}/words` | 用户已跟踪单词及认识 flag |
| GET | `/users/{id}/stats` | 学习统计 |

## 记忆衰减与复习调度

- 回忆概率：`R(t) = exp(-t / S)`，t 为距上次复习的秒数，S 为记忆稳定度。
- **答对**：间隔按 SM-2 风格递增（1 天 → 3 天 → 旧间隔 × ease），ease 小幅上升；连续 5 次且间隔 ≥ 30 天标记为 mastered。
- **答错**：重置为 10 分钟起的短间隔（连续答错退避，封顶 1 天），ease 下降，在复习队列中最高优先级。
- 队列排序：不认识的 learning 词 → 逾期时长 → 累计错误次数 → 词频排名；从未复习的新词按 rank 自动入队。

## 方舟配置与边界

- 使用**火山引擎方舟（Ark）**，OpenAI 兼容入口 `https://ark.cn-beijing.volces.com/api/v3`。
- 语音评估走多模态 `input_audio`（base64 `data` + `format`），中文释义 TTS 走 `/audio/speech`；模型、音色均以方舟控制台已开通项为准，也支持接入点 ID（`ep-xxxx`）。
- **不做本地降级**：API Key 缺失、超时或调用失败时返回 502 并携带错误信息。
- 音频限制：单文件 ≤ 25MB、时长 ≤ 120 分钟。

## 导入完整词表

CSV 表头：`word,phonetic,pos,meaning`，rank 按导入顺序自动分配，已存在的单词自动跳过。

```bash
python scripts/import_words.py path/to/wordlist.csv
```

## 测试

```bash
python -m pytest tests/ -v
```
