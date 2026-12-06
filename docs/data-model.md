# 数据模型

SQLite（`data/vocab.db`），SQLAlchemy 2.0。启动时 `Base.metadata.create_all` + `ensure_sqlite_columns()` 做轻量迁移（给老库补列，不删不改），因此升级版本不需要手工迁移。

## 词级 SRS（早期模块，仍在用）

| 表 | 说明 |
|---|---|
| `words` | 词条：`word`、`rank`（词频排名）、`phonetic`、`pos`、`meaning` |
| `users` | 用户 / 学习者档案：`external_id`（唯一）、`name`（昵称）、`age`、`english_level`（`starter/beginner/elementary/intermediate`，默认 `beginner`）、`new_per_day`（每天新句预算，null = 按最近学习速度自动算） |
| `user_word_states` | 每个用户每个词的状态：`know_flag`、`last_seen_at`、SRS 调度字段（间隔、易度、到期） |
| `review_logs` | 每次复习：`review_type`、结果、时间 |

## 影片学习

### `learning_plans`

| 字段 | 说明 |
|---|---|
| `title` | 影片名（插件匹配用） |
| `tmdb_id` | TMDB id，用于找字幕 |
| `subtitle_path` | 本地 SRT 路径 |
| `age_group` | `kid` / `adult`，影响选句与话术 |
| `status` | `ready` / `learning` / `done` |
| `item_count` | 句子数 |
| `aliases` | 片名别名 JSON（中英双语），插件按标题匹配 |
| `trace_json` | ReAct 过程记录（选句理由、候选） |

### `plan_items`

一句台词一行：

| 字段 | 说明 |
|---|---|
| `seq` | 顺序 |
| `start_ms` / `end_ms` | 字幕 cue 的时间轴（毫秒） |
| `english` / `chinese` | 英文台词 / 片方中文 |
| `focus_words` | 重点词 JSON 数组 |
| `reason` | 为什么选这句 |
| `best_score` / `attempts` / `done` | 学习进度 |

插件只认 `end_ms`（暂停点）与 `start_ms`（回放点），其它字段用于卡片展示。

### `study_sessions`

一次「打开影片到关闭」的会话：`plan_id`、`status`（`active` / `ended`）、`ma_session_id`（与方舟 MA 会话一对一，天然多轮记忆）、`watched_ms`、`total_score`、`passed_items`。

会话可被「自愈」：库里这行被清掉后，`/sessions/{id}/attempt` 会按 `plan_item_id` 所属计划补建一行，并在响应里返回新的 `session_id`。

### `study_events`

每次跟读的明细，由 self-host worker 异步落盘：`action`（`pause` / `read` / `skip`）、`score`、`passed`、`study_ms`、`recognized_english`、`feedback`。

### `sentence_briefs`

按英文原文去重的释义缓存：

| 字段 | 说明 |
|---|---|
| `cefr` / `ielts` / `gre_words` | 难度 |
| `words_json` | `[{word, cefr, meaning}]` |
| `grammar_json` | `[{point, explain}]` |
| `literal` | 字面/常规译法，仅在直译会荒唐时填 |
| `movie_note` | 电影语境里的实际含义 |
| `version` | 口径版本；`BRIEF_VERSION` 升版后旧缓存自动重算 |

### `sentence_reviews`

句子级记忆状态（FSRS-lite），`(user_id, english_norm)` 唯一，同一句在不同影片里共用一份记忆：

| 字段 | 说明 |
|---|---|
| `english_norm` | 归一化英文（小写、去标点、压空格、`’`→`'`），跨影片对齐同一句 |
| `english` / `chinese` / `movie` | 最近一次学到的原文与出处 |
| `stability` | 记忆稳定度（天），决定下次到期时间 |
| `difficulty` | 难度 1–10，答错上调 |
| `reps` / `lapses` | 复习次数 / 遗忘次数 |
| `last_score` / `last_at` | 上次分数与时间 |
| `due_at` | 下次到期时间；`due_at <= now` 即「该复习了」 |
| `plan_item_id` | 最近一次对应的计划项 |

**只写不删**：通过与否都落库（答错正是排期输入）；表由 `create_all` 自动建，老库重启即补上。

### `learning_memories`

一次成功跟读的记忆快照：句子、难度、词汇、语法、纠错要点、分数、等级、是否通过、学习耗时。面板的「学习记录」和画像都读它。

## 关系

```
learning_plans 1─n plan_items
learning_plans 1─n study_sessions 1─n study_events
plan_items     1─n study_events
plan_items     1─n learning_memories
users          1─n sentence_reviews（按 english_norm 去重）
sentence_briefs  ──(english)──  plan_items（逻辑关联，无外键）
```

## 常用查询

```sql
-- 某片还剩几句没学
SELECT count(*) FROM plan_items WHERE plan_id = 5 AND done = 0;

-- 最近的跟读记录
SELECT created_at, score, english FROM learning_memories ORDER BY id DESC LIMIT 10;

-- 今天到期该复习的句子
SELECT english, round(stability, 1), due_at FROM sentence_reviews
WHERE due_at <= datetime('now') ORDER BY due_at LIMIT 10;

-- 今日学习量
SELECT count(*), avg(score) FROM learning_memories WHERE date(created_at) = date('now');
```
