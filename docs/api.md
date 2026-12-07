# API

- Base URL：`http://127.0.0.1:8000`
- 交互式文档：`/docs`（Swagger）、`/redoc`
- 数据格式：JSON；音频以 **base64 字符串** 放在 JSON 里，不传 `multipart`
- 认证：无（仅监听本机，CORS 全开给插件用）
- 学习者隔离：业务接口都认 `X-Profile-Id` 请求头（档案 id）。带上只看该档案的数据；不带只看 `user_id IS NULL` 的老数据；id 不存在返回 404 `{"detail": "档案不存在，请在插件设置里重新选一个"}`

## 错误约定

| 情况 | 返回 |
|---|---|
| 参数不合法 | `422`，FastAPI 默认结构 |
| 资源不存在 | `404` + `{"detail": "..."}` |
| 模型不可用 / 超时 | `503` + `{"detail": "..."}`，插件提示「点重读再试」 |
| 会话不存在 | 试图补建：`attempt` / `word` 会按 `plan_item_id` 恢复会话，并在响应里带新的 `session_id` |

## 计划

### `POST /plans/generate`

```json
{
  "movie": "疯狂动物城",
  "every_minutes": 2,
  "count": 12,
  "age_group": "kid",
  "enrich": true,
  "duration_seconds": 1320,
  "user_id": null
}
```

`every_minutes` 优先于 `count`：按固定间隔覆盖全片，句数由片长决定（100 分钟约 45–50 句）。返回 `plan_id / title / item_count / items`。

`duration_seconds`（60–10800）是当前播放器里视频的时长，插件会自动带上。有它时字幕按「实际时长最接近」挑——同一部剧既有单集也有两集连播的合辑字幕，不传就会挑到 40 多分钟的那条，整段错位；字幕比视频长时只保留视频内的 cue（时间轴不变）。

片名不用自己洗：后端会逐级降级搜索（原串 → 去类型 / 年份 / 评分 → 再去「第 N 季 / 第 N 集」），`episode` / `series` 自动按 `tv` 取字幕。只有英文字幕时不再报错，改为英文单语 + 选句后由模型补中文（trace 里 `english_only: true`、`translate: 英文字幕补中文 N/N 句`）。生成失败时 `detail` 会带真实原因，例如「这部片的字幕没拿到：主字幕源没有可用的 SRT」。

### `POST /plans/{plan_id}/start`

```json
{ "duration_minutes": 20, "start_ms": 305320 }
```

- `duration_minutes`：家长设定的「今天看多久」（插件给 20/30/45/60/90/120 六档），后端算今天这一段的时间窗，窗口外的句子不触发学习；不传 = 覆盖整部片。
- `start_ms`：从影片哪个位置开始，不传就用「第一条没学完的句子」（续播）。
- 返回里带 `window_start_ms / window_end_ms / resume_item_id`，插件据此跳转进度条并到点收尾。窗口只属于这一条会话，不写进计划。
- 每条 item 带 `is_review`：这句是到期该复习的（记忆曲线排期到点），插件据此显示「复习」徽标并换开场话术。

```json
{ "session_id": 12, "plan_id": 5, "title": "Zootopia",
  "items": [
    {"id": 112, "seq": 1, "start_ms": 72000, "end_ms": 75000,
     "english": "A world where prey were scared of predators.",
     "chinese": "那時候食草動物懼怕食肉動物",
     "focus_words": [{"word": "prey", "meaning": "猎物"}, {"word": "predator", "meaning": "食肉动物"}],
     "best_score": 0, "attempts": 0, "done": false}
  ],
  "window_start_ms": 305320, "window_end_ms": 1505320, "resume_item_id": 112 }
```

### `POST /sessions/{session_id}/window`

```json
{ "extra_minutes": 15 }
```

「再看 15 分钟」：把今天的窗口往后延，最多延到计划最后一句 + 1 分钟。返回同上（窗口已更新）。

### `GET /plans/next?title=…&force_new=false`

打开影片时调用，三种 `mode`：

| mode | 含义 | 附加字段 |
|---|---|---|
| `resume` | 这部片还有没学完的句子 | `plan_id`、`profile`、`resume_ms`（上次学到哪）、`pending`（还剩几句）、`due_review`（几句到期该复习）、`review_item_ids` |
| `new` | 已学完或首次，按画像新建 | `plan_id`、`profile`、`note`、`resume_ms` |
| `exhausted` | 全片可用句都学过了 | 无 |

`due_review > 0` 时 `note` 会追加「另外有 N 句到期该复习了」，插件在开始卡上原样显示。

### `GET /plans/match?title=…`

按片名模糊匹配历史计划，返回 `{"matched": true, "plan_id": 5, "title": "Zootopia", "item_count": 38}` 或 `{"matched": false}`。

### `GET /plans/items/{item_id}/brief`

单句学习要点，带缓存（`sentence_briefs`）：

```json
{
  "cefr": "B1", "ielts": "5.0-6.0", "gre_words": [],
  "words": [{"word": "prey", "meaning": "猎物"}],
  "grammar": [{"point": "where 从句", "explain": "…"}],
  "literal": null, "movie_note": null
}
```

`literal` / `movie_note` 只在字面直译会荒唐时出现。

### 其他

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/plans` | 计划列表 |
| `GET` | `/plans/{id}` | 单个计划（含全部句子） |

## 会话与评分

### `POST /sessions/{session_id}/attempt`

整句跟读：

```json
{
  "plan_item_id": 112,
  "study_ms": 3400,
  "voiced_ratio": 0.72,
  "audio_base64": "UklGR..."
}
```

响应（`AttemptResult`）：

```json
{
  "score": 83, "grade": "good", "passed": true,
  "accuracy": 88, "fluency": 80, "pronunciation": 82, "prosody": 78,
  "invalid": false, "invalid_reason": null,
  "recognized": "a world where prey were scared of predators",
  "corrections": [{"type": "pronunciation", "detail": "prey 读成 /preɪ/ 更准", "tip": "…"}],
  "overall_feedback": "…",
  "session_id": 4
}
```

- `invalid=true` 表示这次不算一次跟读（没念完、念错句、全是杂音），`invalid_reason` 可能是 `not_finished` / `wrong_sentence` / `noise`。
- `session_id` 是「会话自愈」后可能变化的新 id，插件应写回本地。
- `end` 对已清理的会话返回零值而不是 404。

### `POST /sessions/{session_id}/word`

单词跟读，字段同上，额外带 `"word": "prey"`；返回 `score / passed / session_id` 与发音建议。

### `GET /sessions/{session_id}/summary`

到点收尾时取「今天学了哪几句」：

```json
{ "session_id": 12, "title": "Zootopia", "minutes": 30, "learned": 2, "passed": 1,
  "avg_score": 71.5, "due_review": 1, "next_due": "2026-12-07T09:00:00",
  "items": [{"plan_item_id": 112, "english": "I am a police officer.", "chinese": "我是警察",
             "score": 88, "passed": true, "start_ms": 72000}] }
```

`items` 按 `start_ms` 排序，插件逐行渲染，点一下重听；`next_due` 是这些句子里最近一次到期时间。

### `POST /sessions/{session_id}/watched`

```json
{ "watched_ms": 1200000 }
```

到点收尾先报一次「今天陪着看了多久」（只增不减）：家长直接关标签页也不会让周报时长变成 0。

### `POST /sessions/{session_id}/end`

```json
{ "watched_ms": 1800000 }
```

结束会话，`watched_ms` 可选（同上，取与已累计值的较大者）；返回本次 `watched_ms / total_score / passed_items / ended_at`。

## 字幕音频对齐

### `POST /subtitles/align`

`multipart/form-data`：

| 字段 | 说明 |
|---|---|
| `plan_id` | 要校准的学习计划 id |
| `audio` | 当前标签页的录音（webm/opus/wav/mp3，≤100MB；插件录的是 180 秒标签音频）。**已有校准记录时可以不带** |
| `video_url` | 播放页地址，作为记录的键（只取 `scheme://host/path`，query/hash 会去掉） |
| `force` | `true` = 忽略已有记录重新识别 |

后端流程：ffmpeg 转 16kHz 单声道 wav → 语音识别出词级时间戳 → SRT 文本与 ASR 词序列做带状 DP 对齐 → 鲁棒拟合分段仿射映射 → 重写 SRT 与 `plan_items` 时间戳 → 按「`video_url` + 模型」写入 `alignment_records`。

同一集第二次进来（`video_url` 归一化后相同、模型没换）直接复用记录：不录音、不跑 ASR，`cached: true`，并且**重算永远从 `*_aligned.srt` 剥回的原始字幕出发**，不会把偏移叠两遍。

识别引擎按 `VOCAB_ASR_ENGINE` 选（响应里的 `engine` 会告诉你实际用了哪个）：

| 引擎 | 需要什么 | 时间戳精度 | 参考耗时 |
|---|---|---|---|
| `whisper` | `pip install faster-whisper`（本地，无云权限） | 词级 | 100 秒音频约 55 秒（M 系列 CPU、`tiny.en`） |
| `ark` | 现有方舟 Key（`doubao-seed-2-1-lite` 音频模型） | 块内按词数摊，约 ±0.3 秒/词 | 100 秒音频约十几个块，几秒 |
| `volc` | 开通 `volc.bigasr.auc_turbo` 的 Volc Key | 词级 | 十几秒 |

成功响应（200）：

```json
{
  "plan_id": 6,
  "subtitle_path": "subtitles/1668_1165773846_aligned.srt",
  "confidence": 0.97,
  "segments": 1,
  "matched_tokens": 89,
  "median_residual_ms": 120,
  "engine": "whisper",
  "model": "whisper:tiny.en",
  "record_id": 3,
  "video_key": "https://www.iqiyi.com/v_abc123.html",
  "cached": false,
  "pieces": [
    {"lo": 0, "hi": 1320000, "slope": 1.0, "intercept": 3000.0}
  ],
  "items": [{"id": 41, "start_ms": 3000, "end_ms": 8000}]
}
```

`pieces` 是分段映射（真实时间 = `slope × 字幕时间 + intercept`），排查用；`items` 是改写后 `plan_items` 的绝对时间，插件直接按 id 覆盖，不再自己做一次映射。

失败情况：

- `422`：锚点不足或匹配率过低，字幕和当前视频不是同一集（`detail` 带原因，原字幕不动）；
- `502`：语音识别调用失败，`detail` 带火山返回的 code / logid；
- `400`：没有校准记录又没上传音频，或音频为空 / ffmpeg 转码失败。

### `GET /subtitles/alignment`

`?plan_id=6&video_url=https://www.iqiyi.com/v_xxx.html[&model=whisper:tiny.en]`

查这一集量过没有。`model` 省略时用当前配置算出来的（如 `whisper:tiny.en`）。命中返回整条记录：

```json
{
  "found": true,
  "id": 3,
  "video_key": "https://www.iqiyi.com/v_abc123.html",
  "engine": "whisper",
  "model": "whisper:tiny.en",
  "offset_ms": 3000,
  "pieces": [{"lo": 0, "hi": 1320000, "slope": 1.0, "intercept": 3000.0}],
  "confidence": 0.97,
  "median_residual_ms": 120,
  "applied_count": 2,
  "updated_at": "2026-12-07T11:20:05"
}
```

没量过返回 `{"found": false, ...}`。单段映射时 `offset_ms` 就是整体平移量（正数 = 字幕要往后推）。

### `POST /subtitles/alignment/apply`

`multipart/form-data`：`plan_id` / `video_url` / `model`（后两个可空）。

只套记录、不碰音频：按记录重写 SRT 和 `plan_items`，`applied_count + 1`，返回同 `/align` 的 `cached: true` 结果。计划的时间轴还是原始值时也能直接套（基线按记录里存的还原，冲突时用仿射逆变换反推）。没有记录返回 `404`。

### `GET /subtitles/alignments`

`?plan_id=6&limit=20` 列出本地所有校准记录（新→旧），回答「哪一集、用哪个模型、量出了多少偏移」。

### `POST /subtitles/alignment/reset`

`multipart/form-data`：`plan_id` / `video_url` / `model` / `all_models=true`。

删掉记录并把 `plan.subtitle_path` 和 `plan_items` 时间恢复成对齐前，下次进来会重新录一遍。

## 学习者档案

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/profiles` | 档案列表（各带计划数与当前水平标签） |
| `POST` | `/profiles` | 新建档案；库里还没有任何档案时，顺带认领 `user_id IS NULL` 的计划与会话 |
| `GET` | `/profiles/{id}` | 单个档案 |
| `PATCH` | `/profiles/{id}` | 改昵称 / 年龄 / 英语水平 |
| `DELETE` | `/profiles/{id}` | 删档案，级联删该档案的计划、句子、会话、事件、记忆 |
| `GET` | `/profiles/{id}/progress` | 该档案的学习进度（句数、均分、最近记录） |
| `GET` | `/profiles/{id}/report?days=7` | 家长周报：近 N 天明细 + 记忆曲线统计 + **下周复习计划** + 每天新句预算 |
| `PATCH` | `/profiles/{id}` | 改档案（`name` / `age` / `english_level` / `new_per_day`）；`new_per_day=0` 表示交回自动 |

```json
// POST /profiles
{ "name": "小雨", "age": 7, "english_level": "beginner" }
// -> { "id": 1, "name": "小雨", "age": 7, "english_level": "beginner",
//      "level_label": "初级", "plan_count": 5 }
```

`english_level` 只收 `starter / beginner / elementary / intermediate`（入门 / 初级 / 中级 / 进阶）。它只决定「起步句子长度」，学满 5 次跟读后按实际表现自动校准。

### `GET /profiles/{id}/report?days=7`

```json
{ "profile_id": 1, "name": "襄襄", "days": 7, "start_date": "2026-11-30", "end_date": "2026-12-06",
  "new_per_day": 6, "new_per_day_auto": false,
  "total_minutes": 96, "total_sessions": 6, "total_learned": 23, "total_passed": 19,
  "avg_score": 78.4, "active_days": 6,
  "due_now": 3, "tracked_sentences": 23, "avg_stability": 4.2,
  "daily": [{"date": "2026-12-01", "sessions": 1, "watched_minutes": 20,
             "learned": 4, "passed": 3, "avg_score": 77.5}],
  "next_week": [{"date": "2026-12-07", "weekday": "周一", "due": 3, "new": 5, "total": 8, "is_weekend": false}],
  "next_week_due": 3, "next_week_new": 35,
  "weak_words": [{"word": "officer", "count": 2}],
  "note": "下周有 3 句到期要复习，按每天 5 句新内容排；复习量来自记忆曲线的到期日。" }
```

- `next_week`：从**明天**起 7 天，每天 `due`（记忆曲线到期句数，逾期统一并入第一天）+ `new`（新句预算）+ `total`；新句预算取近 14 天每天平均新学句数，clamp 到 3–10，无历史默认 5。
- `weak_words`：没念好（`score < 60`）的句子里出现过的重点词计数——不是单词级失败统计（单词跟读不落库）。
- `note` 是给家长看的一句话总结。

## 学习画像与记录

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/learning/profile` | 当前水平、目标词数区间、均分、建议间隔 |
| `GET` | `/learning/today` | 今日句数、均分、耗时 |
| `GET` | `/learning/history?plan_id=&limit=20` | 最近交互（面板「学习记录」） |
| `GET` | `/learning/memories?plan_id=&limit=20` | 学习记忆明细 |

## 早期 API（保留）

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/analysis/line` | 台词拆词、难度、语法点 |
| `POST` | `/learning/speech` | 单段语音的发音/释义/完整性判断 |
| `POST` | `/users` · `GET /users/{id}` | 用户 |
| `GET` | `/words` · `/words/{id}` | 词库 |
| `GET` | `/users/{id}/reviews/due` | SRS 到期复习 |
| `GET` | `/users/{id}/words` | 词状态列表 |
| `POST` | `/users/{id}/learning/records` | 批量记录学习结果 |
| `GET` | `/users/{id}/stats` | 统计 |

## 健康检查

```bash
curl -s http://127.0.0.1:8000/health
# {"status":"ok","chat_model":"…","audio_model":"…","worker_pending":0,"worker_processed":0}
```

## 版本

### `GET /version`

插件进播放页第一件事就是拿它比自己。

```bash
curl -s http://127.0.0.1:8000/version
# {"server_version":"0.5.0","min_extension_version":"0.4.0",
#  "recommended_extension_version":"0.5.0","extensions_url":"chrome://extensions/"}
```

| 字段 | 含义 |
|---|---|
| `server_version` | 后端自己的版本（与 `FastAPI(version=…)`、`/openapi.json` 一致） |
| `min_extension_version` | 低于它插件会被拦下，本页不学习 |
| `recommended_extension_version` | 低于它只提示「插件可更新」，照常学习 |
| `extensions_url` | 扩展管理页地址，插件用它开新标签 |

判定规则（插件侧 `cmpVer`，逐段数值比较）：

| 情况 | 插件行为 |
|---|---|
| `plugin < min` | 全屏卡片「插件该更新了」+ 三步操作 + 打开扩展管理页；本页不学习 |
| `min ≤ plugin < recommended` | 照常学，头部 chip 提示「插件可更新 →」 |
| `plugin > server` | 照常学，chip 提示「后端在跑旧代码 x.y.z」（重启后端即可） |
| `/version` 拿不到（后端没起） | 跳过版本检查，走原来的「连不上后端」提示 |
