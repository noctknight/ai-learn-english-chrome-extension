# Chrome 插件

Manifest V3，只注入爱奇艺播放页（`*://*.iqiyi.com/*`）。全部 UI 挂在 Shadow DOM 里，不和页面样式打架。

```
extension/
├── manifest.json    # 权限、注入点、options 页
├── content.js       # 主体：面板、时间轴触发、朗读、录音、评分、光球（IIFE）
├── background.js    # service worker：所有后端请求的代理（带重试）
├── panel.css        # 少量基础样式（主要样式在 content.js 的 shadow <style> 内）
├── options.html/js  # 设置后端地址（chrome.storage.sync.apiBase）
```

## 通信

content script 不能跨域直连 `127.0.0.1`，所有请求走 `chrome.runtime.sendMessage`，由 background 发起 fetch：

| 消息 | 后端 |
|---|---|
| `NEXT_PLAN` / `MATCH_PLAN` | `GET /plans/next` · `/plans/match` |
| `START_SESSION` / `END_SESSION` | `POST /plans/{id}/start` · `/sessions/{id}/end` |
| `BRIEF` | `GET /plans/items/{id}/brief` |
| `SUBMIT_ATTEMPT` / `SUBMIT_WORD` | `POST /sessions/{id}/attempt` · `/word` |
| `HISTORY` / `TODAY` / `HEALTH` | `/learning/history` · `/learning/today` · `/health` |

## 生命周期

1. `document_idle` 注入 → 建 `host` + `attachShadow` → 渲染面板 → `init()`。
2. `init()` 先 `waitForTitle()`：等 `video.readyState >= 2` 且 `videoWidth > 0`（画面真的出帧）才读标题，最多 8–12 秒；同时过滤「正版视频 / 立即播放 / 免费观看 / 爱奇艺」这类营销词。
3. 成功后 `layout()` 把 `<video>` 压到 `100vw - 面板宽`，面板独占右侧，两者不重叠；面板宽度 `clamp(380px, 34vw, 720px)`，底部留 76px 给播放器控制条。
4. `tick()` 每 250ms 检查时间轴。

## 暂停时机

**句尾暂停**，不是句首：

```js
const endAt = item.end_ms + (state.offsetMs || 0) + 350;   // TAIL_MS=350 留尾音
```

跨过 `endAt`（或加载完成后落在 `endAt ~ endAt+1200` 窗口内）就 `pause()`、展开面板、开始学习。台词完整放完，不会拦腰截断。补触发窗口 15 秒，超出就把这句标成 `triggered` 跳过，避免堵住后面的句子。

学完一句后 `replayLine(item)` 跳回 `start_ms - 300ms` 重放原声；这句已在 `triggered` 里，不会再触发学习。

## 字幕偏移与自动校准

`state.offsetMs` 是「字幕时间轴 − 画面时间」的偏移，来源三种：

1. 手动：面板「提前 0.5s / 延后 0.5s」，写入 `offset:<planId>` + `manual:<planId>=1`，此后自动校准不再覆盖。
2. 自动：播放中每 250ms 扫画面下半部的短文本（先找 `[class*=subtitle|caption]`，找不到再扫 400 个 div/span，用 `isCueNode` 按 video rect 判位置）；字幕文本变化时记下 `video.currentTime`，与匹配到的句子 `start_ms` 相减得样本。
3. 「上次空 → 本次有」取中点，把误差压到 ±125ms；攒 3 个样本取中位数，`|median| ≥ 700ms` 且与现值差 `≥ 200ms` 才写入。

找不到字幕就退避到 2 秒一扫，静默放弃，不影响手动校准。

## 录音

- `getUserMedia({audio: {echoCancellation, noiseSuppression, autoGainControl}})` → `AudioContext`（16kHz）+ `ScriptProcessor` 收 PCM。
- 能量门限检测说话，**静音 1.4 秒**自动停止，最长 **20 秒**；低于 0.6 秒或全程无声直接判无效，不送模型。
- PCM 转 16-bit WAV，读成 base64 交给 background。
- 录音期间光球切 `listening`，用实时 RMS 驱动双纽线大小。

## 朗读

浏览器 `speechSynthesis`，`pickVoice()` 按优先级挑：英文 `Samantha / Ava / Allison / Alex / Google US English`，中文 `Tingting / Meijia / Google 普通话`；没有对应语种 voice 就直接跳过（不硬用错误音色读英文）。

`speak()` 在 `finish` 时按句末标点补静默（句号 320ms、其他 200ms），避免两句连读糊在一起；`speaking` 态的音量包络由 90ms 定时器合成，因为 TTS 的声音拿不到。

## 一次循环的状态机

```
idle ──到句尾──> speaking（示范英文/中文）
                     │
                     ├─> listening（录音）──> thinking（评分）
                     │        ↑                    │
                     │        └── 无效/未过 ───────┘（最多两遍，无效不占次数）
                     └─> 通过 ─> 播「继续欣赏电影吧」─> 收起面板 ─> 回放原声 ─> idle
```

调度上用 `cycleToken` 做取消：用户点「跳过」、切集、面板收起时 token 变化，旧的 `await` 链条自然退出，不会有两个循环同时说话。

## 光球（canvas 粒子）

160 个粒子分三层（外壳 / 内层薄雾 / 游离亮点），几何按 62 单位坐标系写，画布分辨率按实际像素重设（`ResizeObserver` + DPR），所以放大不发虚。宽度占面板 52%，学习卡片展开时（`.shell.busy`）收到 30%。

| 模式 | 动效 |
|---|---|
| `idle` | 环状粒子极慢自转 + 外圈扫描弧带前导点（约 12s 一圈） |
| `thinking` | 粒子排成环，亮光头带指数衰减尾迹顺时针流动（约 3.7s 一圈）+ 淡导轨 |
| `speaking` | 粒子随包络外鼓、脉冲环 |
| `listening` | 双纽线 ∞，A 随 RMS 变大 |

`thinking` 接在读释义、匹配片名、评分三处；`host.dataset.orb` 记录当前状态，`window.__coachDebug()` 打印时间轴与状态，页面上派发 `coach-set-orb` 事件可强制切态（截图/调样式用）。面板收起或标签页在后台时不绘制。

## 今天看多久 / 续播 / 到点收尾

每进一个播放页（重建 `content.js` 就会走到 `init()`）都会先弹 `#startGate`：

1. 显示当前学习者、「上次学到 00:42:10 · 还剩 12 句」；
2. 六档时长（20 / 30 / 45 / 60 / 90 / 120 分钟），默认读 `watchMinutes`；
3. 「开始看电影」→ `START_SESSION` 带 `durationMinutes` 与 `resumeMs`，后端算出今天这一段 `[window_start, window_end]`；
4. 「切换学习者」→ 重新弹档案卡片，选完 `location.reload()`（计划、记录都跟着档案变，整页重来最省事）；
5. 「今天只看电影」→ `state.enabled = false`，不建会话、不打断播放。

拿到窗口后 `seekToPosition(window_start)` 把进度条挪到上次没学完的那句（只往前跳；用户自己拖到更后面就不动它）。头部会多一个 `今天 00:05:05–00:35:05` 的 chip。

`tick()`（250ms）里两道闸门：

- **只在窗口内学习**：`end_ms + offset` 落在 `[start-1s, end]` 之外的句子直接跳过，不打断观影；
- **到点收尾**：播放超过 `window_end` 且当前没有学习卡 → 暂停 + 语音「今天的份额看完了」+ `#endGate`：
  - 先 `GET /sessions/{id}/summary` 渲染今天的句子清单（英文 + 分数，按时间顺序），点某行重听那句；
  - 再 `POST /sessions/{id}/watched` 报本次时长（家长直接关页也不丢）；
  - 「再看 15 分钟」调 `/sessions/{id}/window`，「今天不看了」带 `watched_ms` 结束会话并把 `enabled` 关掉。
- **复习标记**：`/plans/next` 的 `due_review` 显示在开始卡（「其中有 N 句到期该复习了」）；句子 `is_review=true` 时学习卡带淡紫「复习」徽标，开场改说「这句我们之前学过，还记得吗？」。

拖进度条会按新位置重算 `state.triggered`（后面的句子重新可学、前面 5 秒外的算放过去），所以「拖回去重看」不会把句子永久判死。

## 没匹配到计划时

平台页面的 `og:title` 常常是「片名 + 类型 + 年份 + 评分 + 导航」拼在一起，插件先按行剥掉这些噪声行，再拿候选片名逐个试 `/plans/next` 与 `/plans/match`。都没命中时面板给两条路：

1. **改片名重新匹配**：手动填「疯狂动物城」这种干净片名；
2. **生成学习计划**：`POST /plans/generate`（`every_minutes=2`，`duration_seconds` 取自当前 `<video>.duration`），后台跑 ReAct（搜片 → 找字幕 → 选句），通常 1~3 分钟；成功后自动重新匹配并进入「谁在学 + 今天看多久」卡片。失败时把后端返回的真实原因（例如字幕源只有单语）显示在面板里。

带 `duration_seconds` 是为了让后端挑「和这条视频一样长」的字幕：同一部剧的字幕站上既有单集也有两集连播的合辑，光看发布时间会挑到 40 多分钟那条。

## 版本检查

`init()` 的第一件事不是读档案，而是比版本（`fetchVersion()` → `background.js` 的 `VERSION` → `GET /version`）。插件版本号取自 `chrome.runtime.getManifest().version`，逐段数值比较：

| 比较结果 | 表现 |
|---|---|
| 插件 < 后端 `min_extension_version` | 全屏 `#verGate`「插件该更新了」，写明当前 / 需要的版本、三步操作和 `chrome://extensions` 地址；按钮「打开扩展管理页」走 `OPEN_EXTENSIONS`（`chrome.tabs.create`），「这次先不学」直接关掉；本页 `state.enabled = false`，idle 区留「重新检查版本」 |
| 插件 < `recommended_extension_version` | 不拦，头部 chip「插件可更新 →」，点它开扩展管理页 |
| 插件 > 后端 `server_version` | 不拦，chip 显示「后端在跑旧代码 x.y.z」——一般是后端没重启 |
| 后端没起 / `/version` 404 | 跳过检查，落到原来的离线提示 |

版本卡排在建档和时长卡前面：协议对不上时先让人升级，别让人白填一遍资料。开扩展页失败时卡片里会出现一行「手动复制 `chrome://extensions` 打开」。

## 本地存储

| key | 内容 |
|---|---|
| `chrome.storage.sync.apiBase` | 后端地址，默认 `http://127.0.0.1:8000` |
| `chrome.storage.local.offset:<planId>` | 该片字幕偏移（ms） |
| `chrome.storage.local.manual:<planId>` | 手动校准过就锁住自动值 |
| `chrome.storage.local.coachCollapsed` | 面板是否收起 |
| `chrome.storage.local.profileId` | 当前学习者档案 id（每次请求带 `X-Profile-Id`） |
| `chrome.storage.local.watchMinutes` | 上次选的今日时长，下次进来默认选它 |

## 首次引导与多档案

`content.js` 的 `init()` 第一步就 `await ensureProfile()`，之后才开始读计划：

| 后端档案数 | 卡片表现 |
|---|---|
| 0 | 全屏「先认识一下」卡片，昵称 / 年龄 / 4 档英语水平必填，不建完不进主流程 |
| ≥1 且本地没选人 | 「今天是谁来学？」列表，点一下即定 |
| 已有本地 `profileId` | 静默通过，面板标题旁显示昵称 |

卡片是 shadow DOM 里的 `#gate`（`position: fixed` 铺满视口，`z-index` 高于面板），所以视频没出画面、面板还没显示时也能弹。建完档案卡片立即收起，`ensureProfile()` resolve 成 `{id, name, level_label}` 存进 `state.activeProfile`。

**卡片不会把人困住**（三个出口，任选）：

| 出口 | 行为 |
|---|---|
| 底部「先不选」/「今天先不学」 | 关掉卡片；本页 `state.enabled = false`，面板留一个「选学习者」按钮，想学时点回来 |
| `Esc` | 同上 |
| 点卡片外的遮罩 | 同上 |

从「今天看多久」卡片点「切换学习者」进来的选人卡，点「先不选」会**退回时长卡片**（不重载页面），可以来回切；只有真的选了别的学习者才 `location.reload()` 换计划。

切换 / 增删档案走设置页（`options.html`）：`chrome://extensions` → 详情 → 扩展程序选项，或点面板标题旁的昵称 / 卡片底部「管理多个学习者」。设置页里能改 API 地址、建档案、改昵称年龄水平、设为当前、删除。

删除档案会级联删掉该档案的计划与学习记录（后端 `/profiles/{id}` 的既定行为），当前档案被删后插件下次打开会重新让你选人。

## 字幕音频对齐（ASR 对齐）

会话开始后 `content.js` 非阻塞地跑 `syncAlignment(planId)`，整条链路在后台，不打断学习：

1. 先 `GET /subtitles/alignment?plan_id=&video_url=<当前页面地址>`（消息 `GET_ALIGNMENT`）。**量过就直接套用**：`POST /subtitles/alignment/apply` 让后端按记录重写 SRT 与 `plan_items`，响应里的 `items` 按 id 覆盖本地 `state.items`，toast 显示「字幕沿用 12-07 11:20 的校准（whisper:tiny.en，残差 120ms，偏移 3.0s）」。这一步不录音、不跑 ASR。
2. 没量过才录：`background.js` 调 `chrome.tabCapture.getMediaStreamId({ targetTabId })` 拿标签音频流 id（该 API 只能在 service worker 里调）；
3. 确保 offscreen 文档存在（`chrome.offscreen.createDocument`，reason `USER_MEDIA`），把流 id、`planId`、`videoUrl` 发 `START_ALIGN` 给它；
4. `offscreen.js` 里 `getUserMedia`（`chromeMediaSource: "tab"`）+ `MediaRecorder`（webm/opus，1 秒一片），录 180 秒后直接 `POST /subtitles/align`（service worker 没有 DOM，录音和 FormData 都只能在 offscreen 里做）；
5. 后端把 `ALIGN_RESULT` 经 service worker 转发回内容脚本：成功就按响应里的 `items`（绝对时间）覆盖本地句子、弹绿色 toast，失败弹红色 toast，原时间轴不动。

> 前端只做「按 id 覆盖绝对时间」，不再自己算映射——否则计划本来就对齐过时，偏移会叠两遍。

**已经量过的不再重算**：记录按「归一化后的播放页地址（去掉 `?vfrm=...` 这类跟踪参数）+ 模型」存在后端的 `alignment_records` 表。换了 `VOCAB_WHISPER_MODEL` / 换了引擎，`model` 变了就自动作废重新量；同一部片的另一个计划复用同一条记录时，各自的原始时间按 `plan_id` 分开存，互不影响。

想强制重来：在播放页控制台执行

```js
__coachRecalibrate()   // 忽略已有记录，重新录 180 秒并校准
```

注意点：

- `tabCapture` 只在普通标签页有效，切到别的标签或最小化会让流静音；
- offscreen 文档同一时刻只能有一个，对齐结束后 service worker 主动 `closeDocument()`；
- 只录前 180 秒：固定偏移和线性漂移在这一段就能定准，剪辑跳变若发生在更后面，要等下一段录音才能覆盖。
- 录音上传后后端要跑 1~2 分钟（本地 whisper `tiny.en`），这期间插件照常上课，结果回来才改时间轴。

## 权限

- `storage`、`activeTab`、`tabCapture`
- host：`*://*.iqiyi.com/*`、`http://127.0.0.1/*`、`http://localhost/*`

插件没有执行系统命令的能力，所以后端要自己起（或用 `scripts/service.sh` 常驻）。
