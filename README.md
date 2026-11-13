# Vocab Coach API

英语学习纯 API 子项目：按英语常见词频倒排词汇，记录每个用户对每个单词"最后是否认识"的 flag 与时间，基于记忆衰减曲线安排复习（不认识的高频复习、认识的低频复习），并通过大模型判断跟读准确性与含义理解。

## 目录结构

```
vocab-api/
├── app/
│   ├── main.py            # 应用入口，建表 + 播种
│   ├── config.py          # 环境变量配置（前缀 VOCAB_）
│   ├── database.py        # SQLAlchemy / SQLite
│   ├── models.py          # words / users / user_word_states / review_logs
│   ├── schemas.py         # Pydantic 模型
│   ├── srs.py             # 间隔重复 + 遗忘曲线调度
│   ├── llm.py             # 大模型判断（含本地降级）
│   ├── seed.py            # 105 个高频词种子
│   └── routers/           # users / words / reviews / stats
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

# 配置 LLM（可选，不配置则使用本地降级判断）
cp .env.example .env   # 填入 base_url / api_key / model

uvicorn app.main:app --reload --port 8000
# 交互式文档：http://127.0.0.1:8000/docs
```

## API 一览

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/users` | 创建/获取用户（按 external_id 幂等） |
| GET | `/users/{id}` | 用户详情 |
| GET | `/words?skip=0&limit=100` | 词表，按 rank（常见度）升序 |
| GET | `/words/{id}` | 单词详情 |
| GET | `/users/{id}/reviews/due?limit=20` | 到期复习队列 |
| POST | `/users/{id}/reviews/pronunciation` | 上传朗读音频（multipart），语音模态大模型直接判断 |
| POST | `/users/{id}/reviews/meaning` | 提交含义解释/造句（JSON） |
| GET | `/users/{id}/words?know_flag=true` | 用户已跟踪单词及认识 flag |
| GET | `/users/{id}/stats` | 学习统计 |

### 提交跟读示例（音频上传）

```bash
curl -X POST http://127.0.0.1:8000/users/1/reviews/pronunciation \
  -F "word_id=1" \
  -F "target_text=the" \
  -F "audio=@read.wav"
```

### 提交含义理解示例

```bash
curl -X POST http://127.0.0.1:8000/users/1/reviews/meaning \
  -H "Content-Type: application/json" \
  -d '{"word_id":52,"user_answer":"时间，比如 what time is it"}'
```

## 记忆衰减与复习调度

- 回忆概率：`R(t) = exp(-t / S)`，t 为距上次复习的秒数，S 为记忆稳定度。
- **答对**：间隔按 SM-2 风格递增（1 天 → 3 天 → 旧间隔 × ease），ease 小幅上升；连续 5 次且间隔 ≥ 30 天标记为 mastered。
- **答错**：重置为 10 分钟起的短间隔（连续答错退避，封顶 1 天），ease 下降，在复习队列中最高优先级。
- 队列排序：不认识的 learning 词 → 逾期时长 → 累计错误次数 → 词频排名；从未复习的新词按 rank 自动入队。

## LLM 配置与能力边界

- 使用**火山引擎方舟（Ark）**大模型，OpenAI 兼容入口 `https://ark.cn-beijing.volces.com/api/v3`，通过 `.env` 配置 API Key 与模型。
- 跟读判断直接上传音频，以方舟多模态 `input_audio`（base64 `data` + `format`）送入支持音频理解的豆包模型（如 `doubao-seed-2-1-lite-260915`），也可填在线推理接入点 ID（`ep-xxxx`）。
- 含义理解为纯文本判断，走同一 Chat Completions 接口。
- **不做本地降级**：API Key 缺失、超时或调用失败时接口返回 502 并携带错误信息，不会静默使用规则兜底。
- 音频限制：单文件 ≤ 25MB、时长 ≤ 120 分钟；格式按文件扩展名透传（wav/mp3 等，支持范围以方舟音频理解文档为准）。

## 导入完整词表

CSV 表头：`word,phonetic,pos,meaning`，rank 按导入顺序自动分配，已存在的单词自动跳过。

```bash
python scripts/import_words.py path/to/wordlist.csv
```

## 测试

```bash
python -m pytest tests/ -v
```
