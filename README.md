# AI学习API

面向"看电影学英语"的本地化学习平台：ReAct Agent 自动找片、下载合法字幕、生成跟读计划；Chrome 插件在爱奇艺播放到学习点时自动暂停，**以语音交互为主**——先朗读英文标准发音与中文意思，提示用户跟读，自动检测录音结束，判断是否念完整（没念完就重播重录），念完整后再由音频模型评分、给出纠错要点，并把句子、难度、词汇、语法与分数持久化为学习记忆。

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
| 计划规划 ReAct、单句难度分析、主对话 | `deepseek-v4-1-flash-261017` | `VOCAB_CHAT_MODEL` |
| 跟读录音转写、发音/中文释义判断、完整性判断 | `doubao-seed-2-1-lite-260915` | `VOCAB_AUDIO_MODEL` |
| 跟读后的教学决策（过不过、要不要回头补单词、怎么鼓励） | **方舟 Managed Agents**：`movie-english-coach` | `VOCAB_AGENT_ID` |
| 英文标准发音、中文释义播报 | 浏览器 `speechSynthesis`（Web Speech API） | 插件内 `pickVoice()` |

文本与音频模型走火山引擎方舟 OpenAI 兼容接口，`VOCAB_LLM_BASE_URL=https://ark.cn-beijing.volces.com/api/v3`。

> 方舟 `/audio/speech` 在当前账号下对所有 voice 均返回 404、`/v3/models` 也没有 TTS 模型，故 TTS 改用浏览器原生语音合成：英文优先 `Samantha / Ava / Allison / Alex / Google US English`，中文优先 `Tingting / Meijia / Google 普通话`，缺少对应语种 voice 时直接跳过不硬读。

## Managed Agents 学习教练（MA）

管理 Agent 不是零代码应用（`/bots/chat/completions`），而是 `POST /api/v3/agents` 创建、靠「会话 + 事件流」调用：

```bash
./.venv/bin/python scripts/create_agent.py          # 创建 agent + 云沙箱环境，写回 .env
./.venv/bin/python scripts/create_agent.py --show   # 看当前 agent / env
./scripts/service.sh restart                        # 让后端读到新的 VOCAB_AGENT_ID
```

脚本自动完成三件事：建 Agent（`name=movie-english-coach`，`model.id=$VOCAB_AUDIO_MODEL`，system 里写死「拆词 → 判读 → 决策」与 60/90/100 校准）、建云沙箱 `environment`（MA 会话必须带 `environment_id`）、把 `VOCAB_AGENT_ID` / `VOCAB_AGENT_ENV_ID` 写进 `.env`。

运行时分两层（`app/agent/ma.py` + `app/agent/coach.py`）：

1. `POST /sessions/{id}/attempt` 先用音频模型听写并给分项（2~3 秒）；
2. 把这个结果连同本会话最近几条学习记录交给 MA 会话（`study_sessions.ma_session_id` 一对一，天然多轮记忆），agent 返回 JSON：最终分、`corrections`、`next_action`（`drill_word` / `repeat_sentence` / `advance`）、`focus_word`；
3. MA 超时或报错时自动退回纯音频打分，学习不中断。

> MA 的 `user.message` 只接受文本内容块，实测 `input_audio` / `audio` 均返回 400，所以**音频理解仍走 `/chat/completions`**，MA 负责「学完这句下一步干什么」的判断与话术。

## 快速开始

```bash
cd ~/git/ai-learning-api
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # 填入方舟 API Key
./scripts/dev.sh        # 自动释放 8000 端口并启动
```

接口文档：<http://127.0.0.1:8000/docs>。`scripts/dev.sh` 会先杀掉占用端口的旧进程，避免改了代码但旧服务还在跑。

### 后端常驻（推荐）

插件没法替你启动本地进程（浏览器扩展没有执行系统命令的权限），所以把后端交给 launchd 常驻，开机自启、崩溃自动拉起：

```bash
./scripts/service.sh install     # 安装并启动，写入 ~/Library/LaunchAgents/com.aienglish.coach.plist
./scripts/service.sh status      # 看状态与 /health
./scripts/service.sh restart     # 改完代码重启
./scripts/service.sh stop        # 改代码前先停，避免 KeepAlive 把旧进程拉回来
./scripts/service.sh uninstall   # 卸载，恢复手动启动
```

日志在 `/tmp/ai-coach.log`。装上之后就不用再记着"先起服务"，插件探测到连不上时也会直接提示启动方式。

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

播放到计划句子时，**让电影把这句原声完整放完，在句尾（`end_ms` 再留 0.35s 尾音）那一刻暂停**，然后从这一句开始学——孩子先听到真人对白，台词不会被拦腰截断。播放过程中面板上不显示倒计时，只留光球；只有整部片的句子都学完了才提示一句。右侧面板弹出后无需点击，自动进入语音流程：

一句学完（单词 + 整句跟读）后，面板收起并**自动跳回这句的句首，把电影原声再放一遍**（`start_ms - 0.3s` 起播），让「学过 → 再听真人怎么说」形成闭环；这句已进 `triggered`，回放不会再触发一次学习。

1. 状态显示"听我读一遍…"，朗读英文标准发音
2. "再听中文意思…"，朗读中文释义
3. "请跟读，读完停一下"，自动开始录音；检测到说话后静音 1.4 秒自动停止（最长 20 秒）
4. 上传判分：**没念完整**（漏 2 个以上实词、只念半句、跳读）→ 重播英文后自动重录，最多 3 次；**念完整** → 出分

评分卡片显示总分、等级（还差一点 / 通过 / 很好 / 完美）、准确·流利·发音·语调四项分、最多 3 条纠错要点、鼓励语，以及本句的 CEFR / 雅思 / GRE 难度与单词、语法点。通过后 2.6 秒自动恢复播放；未通过按钮变"再读一遍"。

面板占满视频右侧的空白区域（视频铺满时覆盖右侧 35%），依次是：当前句与学习要点、语音状态与评分、**下一步**（接下来 4 句的时间点与台词）、**学习记录**（最近 6 次交互的日期、句子与分数）。

面板默认不显示，等视频真正出画面（拿到 `videoWidth` 或 `readyState`）并开始播放后一次性出现，不会先闪在错误位置；超过 8 秒仍拿不到画面则照常显示，避免非播放页看不到入口。

布局不再浮在画面上：面板出现时把 `<video>` 宽度压到 `100vw - 面板宽`，画面整体缩到左侧、`object-fit: contain` 保持比例，面板独占右侧，两者互不重叠（E2E 断言视频右边缘 + 12px 间隙 = 面板左边缘）。面板宽度随窗口自适应：`clamp(380, 34vw, 720)`；底部留 76px 给播放器控制条，避免挡住全屏/音量按钮。收起面板会把视频样式还原。

点右上角"收起"后面板隐藏，右侧边缘中部留一个圆形"英"悬浮球；点它即可展开回来（收起状态记在本地，刷新页面也还在）。有句子在等你跟读时，悬浮球描边会变成黄色提醒。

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
| GET | `/plans/items/{item_id}/brief` | 单句学习要点：CEFR / 雅思 / GRE / 单词 / 语法（按原文缓存） |
| POST | `/plans/{id}/start` | 开始会话，返回全部句子与进度 |
| POST | `/sessions/{id}/attempt` | 上传整句跟读录音：先判完整性，完整才评分并写学习记忆 |
| POST | `/sessions/{id}/word` | 上传单词跟读录音：先学单词阶段用，只判这个词，不动句子进度 |
| POST | `/sessions/{id}/end` | 结束会话，汇总时长与得分 |
| GET | `/learning/profile` | 当前水平：均分、通过率、目标词数、建议间隔 |
| GET | `/learning/today` | 今日跟读句数与均分 |
| GET | `/learning/history` | 最近交互记录，供面板展示 |
| GET | `/learning/memories?plan_id=&limit=` | 学习记忆：句子、难度、词汇、语法、纠错要点、分数 |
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

## 难度分级与评分校准

**难度**：`app/learning/levels.py` 用 `deepseek-v4-1-flash` 对单句做一次分析，返回剑桥 CEFR（A1/A2/B1/B2/C1）、雅思分数区间（如 5.0-6.0）、GRE 级词汇表、逐词等级与词义、语法点与讲解。结果按英文原文缓存在 `sentence_briefs` 表，同一句只算一次（首次约 3-4 秒，之后秒回）。

**评分校准**（一次音频调用同时完成完整性判断与打分）：

| 表现 | 分数 | 等级 |
|---|---|---|
| 没有明显错误（可能带口音、语速偏慢） | 60 | `pass` 通过 |
| 流畅且发音标准 | 90 | `good` 很好 |
| 重音、语调、语速、口音接近母语 | 100 | `perfect` 完美 |
| 漏词、错词、语法错 | <60 | `retry` 需要再练 |

未念完整（漏 2 个以上实词、只念半句、跳读）直接返回 `complete=false`，分数记 0、不打分、不推进进度，插件端重播重录。

**只评英文**：不再要求复述中文意思，也不因为「没说中文」扣分；`heard_chinese` 字段保留但恒为空。

## 语音学习流程

一到学习点，面板按固定顺序走，全程语音、不用点按钮：

1. **先学单词**：取这句的重点词（最多 3 个，来自 `/plans/items/{id}/brief`），每个词先英文播报示范，再让用户跟读，`/sessions/{id}/word` 判分，没念对最多再读一遍，念完再进下一个词；
2. **再学整句**：整句英文播报示范 → 跟读 → `/sessions/{id}/attempt` 判完整性并打分，**最多两遍**（第一遍没过会把反馈念完、自动接着录第二遍），过了或两遍用完就继续放电影；
3. **不念中文**：中文释义只显示在面板上，不要求说出来，也不算分；
4. 结果里如果 MA 教练判定「某个词反复错」，状态栏会提示先补这个词再重读整句。

全程有中文语音讲解（面向小朋友入门），中英分声线播报，不混着念：

| 时机 | 播报内容 |
|---|---|
| 单词学完 | “我们现在学习下整句。” → 英文原句 → 直接念字幕中文（不加“这句话的意思是”过渡） |
| 每个单词 | 英文单词 → “意思是，〈词义〉。” → “跟我读一遍。” |
| 单词判分 | “非常棒。” / “让我们再试一次。” |
| 整句跟读前 | “整句跟读一下。” → 英文原句 |
| 通过 | 播报教练反馈原句（如“句子基本流畅啦！开头补个 A…”），补的词各念一遍，再说“继续欣赏电影吧。”然后自动继续播放 |
| 没通过（第 1 遍） | 播报反馈原句 → 补的词各念一遍 →“听我读一遍完整句子。”→ 整句示范 →“你来试一次。”→ **自动开始第 2 遍录音**，不用点按钮 |
| 两遍都没过 | 不再拖节奏，直接“继续欣赏电影吧。”放回电影（这句不标记完成，下次还会再练） |
| 单词没过 | “让我们再试一次。”→“听我读一遍。”→ 单词示范 →“跟我读。” |

播报依赖浏览器语音，收尾以 `speechSynthesis.speaking/pending` 为准（中文按 320ms/字兜底、最长 30s），避免长句被提前截断。每条播报念完留一段静默（以句号结尾 320ms、其余 200ms）当自然停顿，两句不会黏在一起。最近 6 条播报（含跳过原因与耗时）记在 `host.dataset.speech`，面板顶部检测不到中文语音时会直接提示。

## 释义口径（跟着电影字幕走）

整句和单词的中文都不再自己另起一套说法，**以片方中文字幕为第一依据**，模型只做「说人话」和「补特殊用法」两件事：

- **单词**：只给一个义项，挑最简单、最常用、5 岁孩子能懂的那一个中文词（一般 2–4 个字），同义词只留一个，不罗列。`prey → 猎物`、`quit → 放弃`、`predators → 食肉动物`。前端还有一层兜底：模型万一仍给出「A；B」，只取第一段。只有这个词在片里用的是不常见引申义时，才写「电影里指 X，通常指 Y」。
- **整句**：默认播字幕译文，「这句话的意思是，〈字幕中文〉」。只有当按字面直译会让小朋友理解错（习语、俚语、反话、双关）时，才改播「这句话，原义是〈直译〉，电影里用来表达〈真实意思〉」。
- 这两个判断由 `app/learning/levels.py` 的分析提示词产出（`literal` / `movie_note` 字段），空字符串就代表「不特殊」；`sentence_briefs.version` 升到 2 后，旧缓存会在下次被点开时自动重算一次。
- 例：`Oh, you don't know when to quit, do you?`（字幕「你真是不放棄啊 是吧?」）→ `literal=不知道什么时候该退出`、`movie_note=一直坚持，不肯放弃`，于是播「原义是不知道什么时候该退出，电影里用来表达一直坚持，不肯放弃」。

## 会话自愈

学习会话在库里丢了（清过学习记录、换过 db 文件、服务重装）时，不再报「会话不存在」让人重读：

- 后端在 `/sessions/{id}/attempt`、`/sessions/{id}/word` 里发现会话缺失，就按 `plan_item_id` 所属计划补建一个会话，正常评分，并在响应里回传新的 `session_id`；
- 前端拿到新 id 自动换绑；如果旧版本后端仍回 404，前端会自己 `START_SESSION` 重建会话，然后**用同一段录音自动补提交一次**，用户不用重读；
- `/sessions/{id}/end` 遇到会话已被清理时返回零值而不是 404，关闭面板不会闪红字。

## 片名识别与字幕偏移

**片名**：爱奇艺这类 SPA 刚打开时 `title` / `h1` 先是「爱奇艺」「正版视频」，所以插件先等页面稳定（视频 `readyState>=2` 或已开始播放，最多等 12s）再读片名，同时把「正版视频」「立即播放」这类营销词一并过滤。然后收集 6 个候选（JSON-LD → og:title → 标题 → 播放器标题栏），逐个清洗（去书名号、去 `-爱奇艺` 后缀、去「在线观看/高清/完整版」等营销词，保留 `Spider-Man` 这种连字符），再把候选依次丢给 `/plans/next`，第一个命中计划的就采用。识别结果挂在 `host.dataset.titles` 上，排查时可在控制台看。

**字幕偏移（自动校准）**：字幕轴和视频流不同源时会差一两秒。插件播放时会盯着画面下方的平台字幕：某句字幕一出现，就记下此刻的 `video.currentTime`，减去这句在学习计划里的 `start_ms`，就是这部片的一个偏移样本；攒够 3 句取中位数，自动写进 `offset`（按 `plan_id` 存 `chrome.storage.local`，下次进同一部片直接生效），面板提示「已按字幕自动校准 +2.2s（3 句样本）」。

- 定位是哪一句用「时间接近 + 文字相似」双条件：只在当前播放位置 ±25s 的句子里找，中文按字符重合率（兼容简繁差异）、英文按去标点后的包含关系，命中率不够就丢弃该样本。
- 字幕出现时刻取「上一次扫描还没字幕 → 这一次有字幕」的中点，误差约 ±0.2s；中位数抖动小于 0.2s 不重复改写。
- 一直找不到字幕（平台没开字幕、字幕画在画布上、页面结构不认识）就把扫描降到 2s 一次，静默放弃；手动「提前 0.5s / 延后 0.5s」仍在，且**手动调过一次之后就锁住**，不会被自动值覆盖。
- 触发点用 `end_ms + offset + 0.35s`（句尾留尾音余量），不是句首；状态看 `host.dataset.debug` 的 `offset` / `calib` / `calibManual`。

## 无效跟读判定

杂音、电视背景声、还没开口就停、念到一半被打断，都不算学习结果：不计分、不写 `learning_memories`、不写 `study_events`、不增 `attempts`、不推进度，记录里也不会出现这一条。

两层拦截，前端那层拦下来连模型都不用调：

| 层 | 判据 | 结果 |
|---|---|---|
| 插件本地（VAD 统计） | 录音 < 500ms | `too_short` 才刚开始就停了 |
| | 峰值 RMS < 0.03 | `silent` 没听到声音 |
| | 有声帧占比 < 12% | `noisy` 只听到零星杂音 |
| 后端 `app/learning/validity.py` | 有声帧占比 < 15% | `noisy` |
| | 没识别出任何英文词 | `silent` |
| | 没念完整 + 与目标句实词覆盖率 < 34% | `noisy` 听到的内容对不上 |
| | 没念完整（覆盖率达标） | `not_finished` 重播原句再读 |

无效录音**不消耗跟读次数**（最多连续 3 次无效才停下提示手动重读），避免孩子刚要开口就被计一次失败。响应里带 `invalid` / `invalid_reason`，插件按原因播报不同提示。


## 面板界面（光球与重置）

面板最上方正中是一个占面板一半宽（约 200px）的贾维斯式光球（canvas 粒子，160 个点分三层：外壳 / 内层薄雾 / 游离亮点，`requestAnimationFrame` 驱动，分辨率按实际像素重设所以放大不发虚），四种状态一眼能辨：

| 状态 | 动效 | 光球下方 |
|---|---|---|
| `idle`（用户在看视频） | 粒子绕中心极慢自转，外圈有一小段扫描弧带着前导点慢慢扫过（约 12s 一圈） | 等待 |
| `speaking`（插件在说话） | 粒子随“语音包络”向外鼓胀、亮度升高，外面套一圈随音量放大的环 | 讲解中 |
| `listening`（在录用户） | 所有粒子沿双纽线跑，形成横着的 ∞，音量来自麦克风实时 RMS | 在听你说 |
| `thinking`（大模型在算） | 粒子排成一圈，一颗亮光头带着指数衰减的尾迹顺时针流动（约 3.7s 一圈），底下是一整圈很淡的导轨，像转圈的进度 | 运算中 |

`thinking` 接在三个会等模型的地方：读句子释义（`BRIEF`）、识别/匹配片名（`NEXT_PLAN` / `MATCH_PLAN`）、跟读评分（`SUBMIT_WORD` / `SUBMIT_ATTEMPT`）；结果回来就自动落回 `idle`，被 `speaking`/`listening` 接管时会自然让位。学习卡片展开时（`.shell.busy`）光球收到 30%，避免把句子和按钮挤出面板。

TTS 的声音浏览器不给你抓，所以 `speaking` 的音量用低频正弦叠加的包络模拟（90ms 更新一次），观感上跟语速同步；`listening` 用的是真麦克风 RMS。当前状态挂在 `host.dataset.orb` 上，`window.__coachDebug()` 也能看。面板收起或标签页在后台时不绘制。

**未匹配电影时**：除了手输片名的「重新匹配」，另有一个「刷新片名，重新识别」——重新等页面稳定、重读标题、重新走一遍匹配（后端连不上时也有这个键，先起服务再点）。

## 数据模型

- `learning_plans` / `plan_items`：计划与句子（时间轴、中英、重点词、最好成绩、是否完成）
- `study_sessions` / `study_events`：观看会话与每次跟读事件（分数、耗时、识别文本）
- `sentence_briefs`：句子难度缓存（CEFR / 雅思 / GRE / 单词 / 语法）
- `learning_memories`：学习记忆（句子、难度、词汇、语法、纠错要点、分数、是否通过、学习耗时）
- `words` / `user_word_states` / `review_logs`：词级 SRS 记忆调度

## self-host worker

`app/worker/local_worker.py` 在本机启动单后台线程消费队列：结构化事件写 SQLite，同时追加 `data/events/YYYY-MM-DD.jsonl`，不依赖任何云服务。可用 `VOCAB_WORKER_ENABLED=false` 关闭。

## 字幕合规

只下载字幕文本（SRT），不含任何影片视频；来源为公开 API，仅用于个人语言学习，不重新分发。已入库的 `subtitles/zootopia_2016_bilingual.srt` 附来源说明。

## 端到端自测（插件）

不用真打开爱奇艺也能验证整条链路：脚本用 Playwright 起一个假影片页面（可 seek 的静音音轨），加载 `extension/`，校验片名匹配、右侧大面板、下一步与历史、到点暂停、语音流程状态、难度徽章与语法点。

```bash
pip install playwright && playwright install chromium   # 仅首次
python scripts/e2e_extension.py --movie 疯狂动物城            # 约 15 秒，验证到语音流程启动
python scripts/e2e_extension.py --movie 疯狂动物城 --full     # 追加完整录音与评分回显（约 3-6 分钟）
```

最近一次结果：9/9 通过，截图输出到 `data/e2e_extension.png`。

## 已知限制

- 评分单次约 2-3 秒：`doubao-seed-2-1` 默认是推理模式，会先写一大段 `reasoning_content` 再回答，把 3 秒的活拖到 70 秒；调用时传 `"thinking": {"type": "disabled"}` 后恢复到 2-3 秒，插件显示"评分中…"期间请勿切走页面。可考虑压缩 `overall_feedback` 字数、`corrections` 上限到 2 条以提速。
- 浏览器 TTS 依赖系统 voice：macOS 的 Chrome 一般可用 Samantha/Tingting；若某语种没有 voice，那句会跳过播报直接进入跟读。
- 中文字幕若为繁体（字幕源 cht 版本），卡片直接显示原文，后续可加简繁转换。
- 真实爱奇艺页面的片名与 `<video>` 选择器按 `h1`/`og:title`/`video` 兜底，若遇到播放器在 iframe 内需再适配。

## 测试

```bash
python -m pytest tests/ -v
```
