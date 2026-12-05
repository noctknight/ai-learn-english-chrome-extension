# 架构

## 设计目标

1. **local-first**：数据、密钥、模型调用都在自己机器上；不依赖任何云端账号。
2. **语音优先**：小朋友不需要读屏，靠中文播报就知道现在该干什么。
3. **不打断观影**：停顿只发生在句子之间，一次学习控制在 30–60 秒。
4. **可降级**：模型超时、会话丢失、字幕对不上，都不能把流程卡死。

## 组件

| 组件 | 位置 | 职责 |
|---|---|---|
| Chrome 插件 | `extension/` | 页面注入、时间轴触发、朗读、录音、评分卡片、光球动效 |
| FastAPI 服务 | `app/` | 计划、会话、评分、画像、字幕、worker |
| ReAct 规划 Agent | `app/agent/react.py` | 搜片 → 下字幕 → 分桶选句 → 重点词 |
| 教学决策 Agent | `app/agent/ma.py` + `coach.py` | 方舟 Managed Agents，决定补词/重来/过关 |
| 字幕侦察 Agent | `app/subtitles/scout.py` | 主字幕源没有中英对照时，去公开字幕站找候选直链 |
| 音频评分 | `app/llm.py` + `app/learning/validity.py` | 转写、完整性与有效性判断、分项打分 |
| 本地 worker | `app/worker/local_worker.py` | 学习事件异步落盘 `data/events/*.jsonl` |
| 学习者档案 | `app/routers/profiles.py` + `app/deps.py` | `users` 行即档案（昵称 / 年龄 / 水平），`X-Profile-Id` 决定看哪一份数据 |
| 存储 | `data/vocab.db` | SQLite，见 [data-model.md](data-model.md) |

## 四条主要数据流

### 0. 学习者档案与隔离（每条请求都会走）

```
插件 background.js
  └─ apiFetch(path)
       ├─ chrome.storage.local.profileId -> X-Profile-Id 请求头
       └─ fetch(base + path)
            └─ 后端 deps.current_profile()
                 ├─ 没有头        -> None   → 只看 user_id IS NULL（CLI / 老插件）
                 └─ 有头 fetch User -> 用它过滤 plans / sessions / events / memories
```

- **档案即 `users` 行**：`name` + `age` + `english_level`（`starter/beginner/elementary/intermediate`，默认 `beginner`）。
- **第一份档案认领孤儿数据**：库里还没有档案时，`POST /profiles` 把 `user_id IS NULL` 的计划与会话挂到新档案，老用户升级不掉进度。
- **属主校验**：`POST /plans/{id}/start` 带档案头且 `plan.user_id != profile.id` → 404「这个计划属于另一个学习者」，避免两个孩子在同一个页面互相串课。
- **会话继承属主**：新建或用 `plan_item_id` 补建 `StudySession` 时，`user_id` 取 `plan.user_id`，跟读记录天然按档案分开。
- **档案影响排课**：`_student_hint()` 把昵称 / 年龄 / 自评水平 / 目标句长 `[word_lo, word_hi]` 拼进 ReAct 的 system prompt；`build_profile()` 在前 5 次跟读内按自评水平起步，之后按实际表现校准。


### 1. 生成计划（离线，一次）

```
POST /plans/generate
  └─ ReactPlanner
       ├─ 搜索影片（标题 / 年份 / tmdb id）
       ├─ 下载 SRT（The Subtitle Database 公开 API）→ subtitles/
       ├─ 解析 cue（时间轴 + 中英文本）
       ├─ 按 every_minutes 或 count 分桶，每桶挑一句「适合当前水平」的台词
       ├─ 为每句生成 focus_words（重点词）
       └─ 落库 learning_plans / plan_items
```

选句约束：单句长度在画像的词长区间内、同一桶内不重复、尽量挑有实义词的句子。`enrich=true` 时同步生成重点词，否则首次学习时再补。

#### 字幕兜底：主源拿不到中英对照时

```
fetch_timeline(tmdb_id, movie)
  ├─ 主源 list_subtitles → pick → download
  │    └─ _looks_bilingual? 是 → 直接用
  └─ 否 → scout.find_candidates(movie, year, tmdb_id)     # MA subtitle-scout，结果缓存 7 天
       ├─ agent 只回候选直链（http/https，拒内网/磁力/网盘），后端自己下载校验
       ├─ 下载：.srt / .srt.gz / .zip（取包里最大的 .srt，整体上限 8MB）
       ├─ 单个文件就是中英对照 → 用它
       └─ 只有中文或只有英文 → merge_cues() 按时间轴双指针合并 → 写 <片名>_merged.srt
```

两个约束值得留意：agent 不传文件、只传 URL，避免信任远程内容；合并时匹配率低于 50% 就当版本不同直接放弃，宁可报错也不给错行。首次兜底要真翻站点，通常 30–90 秒，最坏会吃满 agent 超时（默认 210 秒）；候选缓存 7 天，命中后是毫秒级。

### 2. 打开影片（每次）

```
插件读到片名 → GET /plans/next?title=…&force_new=false
  ├─ resume     这部片还有没学完的句子 → 直接续学（返回 plan_id）
  ├─ new        已学完 / 无计划 → 按画像新建（排除学过的句子）
  ├─ exhausted  全片可用句都学过了 → 面板提示换片
  └─ 兜底 GET /plans/match?title=… 按片名模糊匹配历史计划
```

拿到 `plan_id` 后 `POST /plans/{id}/start` 建会话，一次性返回全部句子（含 `start_ms / end_ms / english / chinese / focus_words / done`），插件本地按时间轴触发，之后不再逐句问后端。

### 3. 一次学习循环（在线）

```
视频播到 end_ms + 350ms
  ├─ pause() + 展开面板
  ├─ GET /plans/items/{id}/brief        （CEFR / 词汇 / 语法，带缓存）
  ├─ 单词 1..3：朗读 → 录音 → POST /sessions/{id}/word
  ├─ 整句：朗读英文 → 读中文 → 录音 → POST /sessions/{id}/attempt
  │    └─ 音频模型转写打分 → MA 教练决策（next_action）
  ├─ 最多两遍（无效录音不占次数）
  └─ 收起面板 → 跳回 start_ms - 300ms 重放原声
```

## Agent 分层

| 层 | 输入 | 输出 | 失败时 |
|---|---|---|---|
| `validity.py` | 转写文本 vs 目标句 | 是否念完整 / 是否念的是这句 | 本地规则，无网络 |
| 音频模型 | WAV base64 | 转写、准确/流利/发音/语调、纠错 | 返回 503，插件提示重读 |
| MA 教练 | 上一步结果 + 最近几轮记忆 | 最终分、`next_action`、鼓励话术 | 退回纯音频打分，学习继续 |
| `levels.py` 释义 | 句子 + 片方字幕 | CEFR / 雅思 / 词汇 / 语法 / 直译 | 缓存兜底，失败只缺卡片细节 |

`BRIEF_VERSION` 是释义口径的版本号，改口径时升版，旧缓存自动重算。

## 降级矩阵

| 故障 | 表现 | 处理 |
|---|---|---|
| 后端没起 | 面板提示「连不上本地服务」+ 刷新键 | 用户启动服务后点刷新 |
| 会话被清库清掉 | 评分 404 | 后端按 `plan_item_id` 补建会话并回传新 `session_id`，插件用同一段录音补提交一次 |
| MA 超时 / 报错 | 无 | 自动退回音频模型分数 |
| 字幕与画面有偏移 | 暂停点偏早/偏晚 | 播放中扫字幕自动校准；手动「提前/延后 0.5s」锁死后不再自动改 |
| 模型开推理导致评分慢 | 「评分中」很久 | 调用时 `thinking: disabled` |
| 页面标题是「爱奇艺」 | 匹配不到计划 | 等画面出帧再读标题 + 营销词过滤 + 手动改片名 |

## 相关文档

- 插件内部机制：[extension.md](extension.md)
- 接口细节：[api.md](api.md)
- 表结构：[data-model.md](data-model.md)
