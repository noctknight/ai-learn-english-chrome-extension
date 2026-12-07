# 路线图与 TODO

这份文档是排期依据，不是愿望清单：每条标了优先级、依赖和验收标准，能直接拆成 Issue。

排序原则：**先把「对」做稳，再把「广」做大，最后把「深」做透。**

| 优先级 | 含义 |
|---|---|
| P0 | 影响当前唯一站点（爱奇艺）的正确性，或阻塞其他工作 |
| P1 | 用户明确要的能力（多站点、记忆曲线） |
| P2 | 体验与工程债，不阻塞主线 |

---

## M0 · 多学习者档案（已交付）

一台机器上多个小朋友各用各的档案：昵称、年龄、英语水平自评互相独立，学习计划、跟读记录、MA 会话按档案隔离。

### 已交付

- **档案即 `users` 行**：新增 `age`、`english_level`（`starter / beginner / elementary / intermediate`，默认 `beginner`），`ensure_sqlite_columns()` 做轻量迁移。
- **`/profiles` CRUD**：`GET/POST /profiles`、`GET/PATCH/DELETE /profiles/{id}`、`GET /profiles/{id}/progress`；**第一个档案自动认领** `user_id IS NULL` 的历史计划与会话，老用户升级后不会「计划全丢」。
- **请求级隔离**：插件每个请求带 `X-Profile-Id`；不带该头只看到 `user_id IS NULL` 的数据（CLI 与旧脚本继续可用），带了非法 id 返回 404「档案不存在」。
- **按档案过滤**：`/plans/generate|list|match|next`、`/plans/{id}/start`（属主校验）、`StudySession.user_id`（继承计划属主）、`/learning/profile|today|history|memories` 全部按档案走。
- **排课参考档案**：`_student_hint()` 把昵称 / 年龄 / 自评水平 / 目标句长写进 ReAct 的 system prompt；`build_profile` 在前 5 次跟读内按自评水平起步（初级 4–9 词、中级 7–14 词），之后按实际表现校准。
- **插件侧**：首次使用、没有任何档案时弹全屏设置卡片强制建档；有档案但没选人时问「今天是谁来学？」；头部昵称按钮进设置页（`options.html`）管理多档案。
- **测试**：`tests/test_profiles.py`（CRUD、计划隔离 + 开课 404、首档案认领孤儿计划）；e2e 覆盖「卡片弹出 → 建档 → 收起 → 面板显示昵称」三段。

### 后续

- [ ] 切换档案不重载页面：切完直接换 `/plans/next` 的进度（现在要等一次请求）
- [ ] 家长视角：`/profiles/{id}/progress` 接进周报，按档案导出
- [ ] 头像 / 主题色：三四个孩子同屏时更好认
- [ ] 水平自评可回头改：学满 20 句后按均分提示「可以升到中级」
- [ ] 删除档案目前级联删计划，后续给「只删档案、保留计划」的选项
- [ ] 同一台机器用多个 Chrome 用户目录同时学（现在靠一个 `profileId`，同时开会互相顶）

---

## M0.5 · 今日时长与续播（已交付）

小学生一次看完整部片效率很低：现在每进一部片先由家长定「今天看多久」，插件只在这一段里教学，到点自动收尾，下次从断点续播。

### 已交付

- **今日时长**：`POST /plans/{id}/start` 收 `duration_minutes`（插件给 20 / 30 / 45 / 60 / 90 / 120 六档），后端按「上次没学完的那句 → +N 分钟」算时间窗，落在 `study_sessions.window_start_ms / window_end_ms`。窗口只属于这一条会话，不写进计划。
- **续播**：`GET /plans/next` 多返回 `resume_ms`（第一条没学完的句子起点）与 `pending`；插件拿到会话窗口后把进度条挪过去，只往前跳。
- **窗口内才教学**：`content.js` 的 `tick()` 跳过窗口外的句子，观影不被无谓打断；拖进度条会按新位置重算「已放过去」，拖回去还能学。
- **到点收尾**：播到 `window_end` 自动暂停 + 语音「今天的份额看完了」+ 收尾卡片；「再看 15 分钟」调 `POST /sessions/{id}/window` 延窗，「今天不看了」结束会话并关掉本页学习。
- **进片先配置**：`#startGate` 每次进播放页都弹，显示当前学习者与上次进度，可现场「切换学习者」（选完重载页面）或「今天只看电影」。
- **测试**：`tests/test_window.py` 四个用例（从续播点起算、窗口不超过最后一句、延窗、不传时长覆盖全片）；e2e 覆盖「弹配置 → 选 20 分钟 → 续播到 01:12 → 到点收尾 → 再看 15 分钟」。

### 后续

- [ ] 时长选项支持自定义（家长填 25 分钟这种）
- [x] 今天的累计时长算进 `/learning/today`，家长能看「本周看了几段、共多久」（周报的 `daily[].watched_minutes`；到点收尾时 `POST /sessions/{id}/watched` 落库）
- [x] 到点收尾时给一份「今天学了哪几句」的小结，可朗读（`GET /sessions/{id}/summary` + 收尾卡清单，点行重听）
- [ ] 跨天自动清空窗口（现在窗口挂在会话上，第二天新会话自动重新算）

---

## M0.6 · 版本对齐（已交付）

插件是 `--load-extension` 加载的，没有商店自动更新；后端一改接口，用户手里可能还是旧插件。现在两边都有版本号，进页面先对一次。

### 已交付

- **`GET /version`**：返回 `server_version` / `min_extension_version` / `recommended_extension_version` / `extensions_url`，三个版本号由 `VOCAB_APP_VERSION` 等环境变量控制。
- **硬闸**：插件版本低于 `min_extension_version` → 全屏卡片说明「插件 0.1.0 < 需要的 0.4.0」、三步更新操作、`chrome://extensions` 地址，并给「打开扩展管理页」按钮（`chrome.tabs.create`，网页里的 `<a href="chrome://…">` 是被浏览器禁止的）。
- **软提示**：低于 `recommended` 只是头部 chip 变色可点；插件比后端新时提示「后端在跑旧代码」，提醒重启服务。
- **一致性**：`tests/test_version.py` 断言 `/version` 字段形状，并强制 `manifest.json` 的 `version == recommended_extension_version`，避免两边只改一边。

### 后续

- [ ] 真正的自动更新：企业策略下发或自建 `update_url` 分发 crx
- [ ] 版本卡里区分「你这版是 git 加载的」与「安装包安装的」，给出对应命令（现在是统一的 `git pull` + 刷新）
- [ ] 后端接口的破坏性变更前先抬 `min_extension_version`，把这条写进发布检查清单

---

## M1 · 多站点支持（P1）

现在 `extension/manifest.json` 只声明 `*://*.iqiyi.com/*`，`content.js` 里也硬编码了爱奇艺的标题结构。要支持更多站点，核心不是「再写一个 content script」，而是把**播放器差异**收口。

### 设计

新增 `extension/adapters/`，每个站点一个适配器，统一接口：

```js
{
  id: "iqiyi",
  matches: ["*://*.iqiyi.com/*"],
  findVideo(),            // 主 <video>（排除广告、预览）
  isReady(v),             // 画面真的出帧
  titleCandidates(),      // 片名候选（含站点名过滤）
  inPlayerUi(el),         // 判断某元素是不是播放器控件层（布局用）
  subtitleRoot(),         // 字幕容器，null 表示不支持自动校准
}
```

`content.js` 只依赖这个接口，站点判断在启动时选一次；没有适配器就降级成「通用 HTML5 播放器」模式（简单 `document.querySelector('video')` + `document.title`）。

### 任务

- [ ] 抽 `adapters/iqiyi.js`，把现有逻辑搬过去（纯重构，e2e 断言不变）
- [ ] `adapters/generic.js`：任意站点可暂停、可跟读，只是片名要手输
- [ ] `adapters/tencent.js`（`v.qq.com`）：标题在 `.video_title`、播放器是自绘控件
- [ ] `adapters/bilibili.js`（`bilibili.com/bangumi/play/`）：CC 字幕直接来自接口，可拿整段时间轴
- [ ] `adapters/youtube.js`：`player.getCurrentTime()`，字幕从 `captionTracks` 拉
- [ ] 全屏 / 画中画 / 倍速下的时间轴一致性（`playbackRate` 影响 `currentTime` 增速，但 `currentTime` 本身仍是媒体时间，确认无需换算）
- [ ] 每个适配器配一个 Playwright 假页面，e2e 参数化
- [ ] 文档：`docs/extension.md` 增加「新增站点」小节 + PR 模板勾选项

### 验收

- 每个站点：到点暂停误差 ≤ 0.5s；面板不遮挡控件；片名识别正确率 ≥ 90%（人工抽 10 个播放页）。
- 不支持 DRM（Netflix / Disney+）——明确不做，写进 README 已知限制。

### 风险

- 站点改版会让选择器失效：适配器要「失败即降级」，不能整页报错。
- B 站 / YouTube 的字幕时间轴与视频严格对齐，反而可以省掉自动校准。

---

## M0.7 · 字幕语种与时长兜底（已交付）

现状：不少剧（如《老友记》）在主字幕源只有英文字幕，中文一条都没有；同一部剧的字幕文件还混着单集、两集连播、整季打包，按「最新发布」挑必然错位。

### 已交付

- **英文单语**：`fetch_english_timeline()` 先按 `lang=en` 翻两页，再走字幕 scout；双语拿不到时不再整条链路失败。trace 记 `english_only`。
- **模型补中文**：`llm.translate_lines()` 每 40 句一批调 `chat_json`，只补缺中文的句子，失败批次跳过不阻塞；`plan_items.chinese` 与原有的对照链路一致。
- **按时长挑字幕**：`rank_english(candidates, duration_ms)` 用「cue 数 × 2.6s ≈ 时长」排序，下载后再用最后一条 cue 的真实 `end_ms` 复核；差太多的换下一条。字幕比视频长时裁掉视频之后的 cue。
- **插件传时长**：`generatePlan()` 把 `findVideo().duration` 传成 `duration_seconds`。
- **ASR 音频对齐（0.6.0）**：`app/subtitles/asr.py` 支持三种引擎（本地 faster-whisper / 方舟音频模型分块 / 火山 flash），`auto` 按可用性挑；没有 `volc.bigasr.auc_turbo` 权限也能用前两种。火山 flash 识别出词级时间戳，`alignment.py` 做带状 DP 序列对齐 + 鲁棒分段仿射拟合，重写 SRT 与 `plan_items`；插件侧 `tabCapture` + offscreen 录 240 秒标签音频。选错集（匹配率过低 / 锚点不足）直接拒绝改写。

### 后续

- [ ] 让用户指定「第几季第几集」：目前只能靠时长和 ASR 匹配猜，看的集和字幕不是同一集时仍可能偏（需要字幕源提供 per-episode 数据）。
- [ ] 对齐覆盖全片：现在只录前 240 秒，更后面的剪辑跳变要分段录音才能覆盖。
- [ ] 缓存「片名 → 已选字幕 / 已对齐映射」，同一部剧第二次生成不再重新探测。

---

## M2 · 记忆曲线驱动排课（第一步已交付，P1）

现状：`plan_items.done` 只是布尔值，学完就再也不出现；`user_word_states`（SRS）建好了但**没接进电影流程**。结果就是「学过就忘」，且计划只按时间轴均匀铺，不按遗忘风险。

### 已交付（句子级第一步）

- **`app/learning/fsrs.py`**：FSRS-lite 纯函数——`grade_of` 把分数分四档，首次 good 1 天、easy 2 天、hard 0.8 天、again 0.4 天；后续成功按 `stability × (1 + 0.8 × ease)` 拉长（难度越低 bonus 越大），失败 `stability × 0.3`、`difficulty +0.8`、`lapses +1`；`normalize()` 做跨影片的句子指纹（小写、去标点、压空格）。
- **`sentence_reviews` 表**：`(user_id, english_norm)` 唯一，通过与否都写（答错正是排期输入）；`create_all` 自动建表，老库重启即补。
- **回写**：`POST /sessions/{id}/attempt` 落 `learning_memories` 之后同步更新记忆状态。
- **排课**：`/plans/next` 与 `/plans/{id}/start` 用到期句映射回当前片里的同一句，标 `is_review`；`due_review` / `review_item_ids` 给插件显示「其中有 N 句到期该复习了」。
- **插件**：复习句带淡紫「复习」徽标，开场改说「这句我们之前学过，还记得吗？」。
- **统计**：`/profiles/{id}/report` 给出 `due_now` / `tracked_sentences` / `avg_stability`，并按到期日算出下周每天复习量。
- 测试：`tests/test_fsrs.py`（8 条）+ `tests/test_reviews.py`（6 条）。

### 目标

用间隔重复（FSRS 或 SM-2）管理**句子**和**单词**两条复习队列，让 `GET /plans/next` 在新建计划时按比例插入复习内容。

### 设计

1. **新增 `sentence_reviews` 表**

```sql
CREATE TABLE sentence_reviews (
  id INTEGER PRIMARY KEY,
  plan_item_id INTEGER REFERENCES plan_items(id),
  english TEXT,            -- 句子指纹，跨影片复用（同一句出现在别的片里也能复习）
  stability REAL,          -- FSRS 记忆稳定度
  difficulty REAL,         -- FSRS 难度
  reps INTEGER,            -- 成功复习次数
  lapses INTEGER,          -- 遗忘次数
  last_score INTEGER,
  due_at DATETIME,
  updated_at DATETIME
);
```

2. **评分回写**：`POST /sessions/{id}/attempt` 成功后，按分数更新 S/D（FSRS 的 `review()`），失败则 `lapses += 1`、`due_at` 提前。
3. **排课混合**：`/plans/next` 生成计划时：

```json
{"mix": {"review": 0.3, "new": 0.7}, "max_review": 10}
```

- 先取 `due_at <= now` 的句子按「遗忘风险」排序；
- 复习句若属于别的影片，仍插进当前计划（字幕时间轴按当前片重新匹配；匹配不到就降级为「纯朗读复习」，不占时间轴）；
- 新句按画像的词长区间与间隔挑。

4. **词级联动**：句子里 `focus_words` 若在 `user_word_states` 里 due，单词环节优先练它们。
5. **可解释**：面板上标「复习」徽标，让孩子知道为什么这句又出现了。

### 任务

- [x] `app/learning/fsrs.py`：FSRS-lite 参数与 `review(state, score) -> state`（纯函数，8 条单测）
- [x] 表 + 迁移（`create_all` 建 `sentence_reviews`，无需迁移脚本）
- [x] attempt 后写回（通过与否都写）；`done` 不再等价于「不再出现」
- [ ] `/plans/next` 支持 `mix` 参数，默认 0.3（当前实现是「到期句直接回炉，不带比例」，比例留给下一步）
- [ ] 跨影片句子匹配：按 `english` 归一化（小写、去标点）查当前片字幕 cue
- [x] 面板「复习」徽标 + 语音提示「这句我们之前学过，还记得吗」
- [x] 统计：周报里给 `due_now` / `tracked_sentences` / `avg_stability`（`/learning/profile` 暂未加）

### 验收

- 同一句在学完后第 1 天、第 3 天、第 7 天各出现一次（可用时间旅行单测：`freeze_time` 连续推进）。
- 分数越低的句子 `due_at` 越近；连续三次 90+ 的句子间隔 ≥ 21 天。
- 复习句占比可配置，默认 30%，且不超过计划总句数的一半。

### 待定

- FSRS 需要全局参数拟合，冷启动阶段用默认参数 + 按分数线性调 `stability`；等积累 ≥ 200 次复习再考虑拟合。
- 句子级和单词级是否共用一套调度器（建议分开，粒度不同）。

---

## M3 · 体验与工程债（P2）

### 体验

- [x] 家长报告：周报（时长、句数、均分、常错的重点词、下周复习计划），可复制 Markdown（设置页）
- [x] 多孩子档案：已交付，见 [M0](#m0--多学习者档案已交付)
- [ ] 离线模式：预生成 `sentence_briefs` + 预合成中文语音文件，断网也能跟读（评分仍需要网）
- [ ] 全屏播放时面板改为浮层，不挤压画面
- [ ] 倍速播放（1.25x / 1.5x）下暂停点与回放点的容差验证

### 工程债

- [ ] 数据迁移：库里 5 个同名 `Zootopia` 计划合并成一个（保留句数最多的，其余归档）
- [ ] 早期 API（`/analysis/line`、`/learning/speech`、`/users/*`）标注 `deprecated=True`，下一个大版本移除
- [ ] `scripts/e2e_extension.py` 的 Playwright 依赖写进 `requirements-dev.txt`，不再依赖 `/tmp/pwenv`
- [ ] 字幕不入库：改为运行时下载 + 本地缓存，仓库只留一份极小的测试 cue
- [ ] 会话自愈补并发测试（同一 `plan_item_id` 两个请求同时到达）
- [ ] `content.js` 已 1700+ 行，拆成 `ui.js` / `flow.js` / `audio.js` / `adapters/`（无打包步骤，用 `importScripts` 或按顺序注入）

---

## M4 · 分发（P2）

- [ ] GitHub Actions：`pytest` + `node --check` + 无头 e2e（用假音频），PR 必过
- [ ] Release 产物：插件 zip（带版本号）+ `setup` 脚本，附 checksum
- [ ] 落地页（GitHub Pages）：一段 30 秒演示 + 三步安装
- [ ] 版本策略：插件 `manifest.version` 与后端 `FastAPI(version)` 在 CHANGELOG 对齐

---

## 明确不做

- DRM 平台（Netflix / Disney+ / 爱奇艺 VIP 加密流）——技术上绕不过，也不该绕。
- 云端账号与同步——local-first 是设计前提。
- 内置影片或整片字幕分发——版权。
- 通用「口语陪练」聊天——产品定位是「看电影这一件事做好」。

---

## 怎么用这份文档

- 一行任务 = 一个 Issue，标题直接用任务文本，正文补验收标准。
- 开工前把对应任务标成 `in progress` 并在这里加 `[x]` 只在**合并后**勾。
- 优先级变动就改这张表，不另开文档。
