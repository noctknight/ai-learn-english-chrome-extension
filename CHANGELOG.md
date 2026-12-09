# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [SemVer](https://semver.org/lang/zh-CN/)。

## [0.8.0] - 2026-12-09

### 版本

- 后端 `app_version` / `recommended_extension_version`：`0.7.0` → `0.8.0`；插件 `manifest.json` 同步 `0.8.0`（有单测盯着两者一致）。
- `min_extension_version` 仍是 `0.4.0`，接口向后兼容；老插件连新后端照常能用（只是不会自动发现端口）。

### 新增

- **首次启动自动分配端口**：不再写死 8000。启动器 `app/serve.py` 在绑定前读 `~/.ai-english-coach/config.json`，没有就在 `10000-10049` 里随机挑一个能 bind 的端口写进去（目录 `0700`、文件 `0600`、原子写），之后每次复用。显式 `--port` / `VOCAB_PORT` 优先，被占直接报错，不偷偷换端口。
- **插件自动发现后端**：`background.js` 并行扫 10000-10049，只认 `/health` 里 `service === "ai-english-coach"` 的响应；选项页默认「留空 = 自动发现」，新增「自动检测」按钮，手填地址则固定使用（清空保存 = 回自动发现）。网络抖动清缓存后重扫一次。
- **Edge / Opera 支持**：内置页地址按 UA 返回 `edge://extensions` / `opera://extensions` / `chrome://extensions`；`ALIGN_TAB` 先检查 `chrome.tabCapture` / `chrome.offscreen` 是否存在，缺失时返回「当前浏览器不支持标签页录音，跳过字幕校准（不影响正常学习）」。
- **Windows 常驻**：新增 `scripts/service.ps1`（install / status / start / stop / restart / uninstall），写 VBS 到「启动」文件夹用 `pythonw -m app.serve` 隐藏窗口拉起，日志 `%USERPROFILE%\.ai-english-coach\server.log`，不需要管理员权限。
- `/health` 增加 `service` / `port` 字段，供插件识别与排查；`--print-port` 只打印端口（没有就分配），脚本和文档都用它取端口。
- 环境变量 `VOCAB_PORT_BAND`（端口区间）、`VOCAB_CONFIG_DIR`（配置目录）、`VOCAB_PORT`（仅本次启动）。

### 变更

- `scripts/dev.sh` / `dev.ps1` / `service.sh` / `setup.sh` / `setup.ps1` 重写为「先取端口再启动」的薄壳，统一走 `python -m app.serve`；launchd plist 不再带 `--port 8000`。
- 插件离线态文案改为「连不上本地服务（后端没启动？）」并给出 macOS / Windows 的启动命令，不再提 8000。

### 修复

- `--print-port` 只读配置：以前服务自己在跑时再查一次端口，会把「被自己占着」当成冲突、偷偷换一个新端口写回配置，下次重启端口就漂了。现在只有端口被**别的程序**占用才换；配置端口上已经是本项目的后端时，第二次启动直接报错并提示用 `restart`。
- `service.sh` 在拿不到 GUI domain 的 shell 里 `launchctl bootstrap` 报 `I/O error 5` 时自动退回 `launchctl load -w`；健康检查改成轮询 20 秒，不再冷启动期间误报「连不上」。
- `dev.sh 10020` / `dev.ps1 -Port 10020` / `PORT=10020 service.sh` 不再先做「端口是否空闲」预检（那个端口往往正被上一个实例占着，会被自己判成冲突），改为先释放再启动。
- 8000 被其它服务占用时启动失败、插件连错端口的问题（端口独占检测在 Windows 上用 `SO_EXCLUSIVEADDRUSE`，mac/Linux 先 connect 再 bind）。

### 安装

- README / `docs/install.md`：环境要求加 Edge，新增「端口不是 8000」说明段，health/docs 示例统一用 `--print-port` 取端口，第 6 节拆成 Chrome / Edge 两套步骤，Windows 5.6 改为 `service.ps1`；`docs/configuration.md` 补运行时配置与端口决策顺序；`docs/troubleshooting.md` 补「插件找不到本地服务」「端口被占」「Windows 常驻没起来」「Edge 跳过校准」。

## [0.7.0] - 2026-12-07

### 版本

- 后端 `app_version` / `recommended_extension_version`：`0.6.0` → `0.7.0`；插件 `manifest.json` 同步 `0.7.0`（有单测盯着两者一致）。
- 本次只改了插件与后端，接口向后兼容，`min_extension_version` 仍是 `0.4.0`。

### 新增

- 校准记录持久化（`alignment_records` 表）：按「归一化后的播放页地址 + 模型」记录一次对齐的结果——`video_url` / `video_key`（去掉 `?vfrm=...` 跟踪参数）、`engine` / `model`（如 `whisper:tiny.en`）、`base_srt` / `aligned_srt`、分段映射 `pieces`（offset 就在 intercept 里）、每个计划对齐前的 `plan_items` 时间、被复用次数。
- 同一集第二次进来不再重算：插件会话开始先 `GET /subtitles/alignment`，命中就 `POST /subtitles/alignment/apply` 直接套偏移，不录音、不跑 ASR，toast 显示「字幕沿用 xx 的校准（模型，残差，偏移）」；没命中才录 180 秒。
- 新接口：`GET /subtitles/alignment`、`GET /subtitles/alignments`（列出所有记录）、`POST /subtitles/alignment/apply`（只套用）、`POST /subtitles/alignment/reset`（删记录并恢复原始时间轴）。
- `POST /subtitles/align` 新增 `video_url` / `force` 字段，`audio` 变为可选（有记录时可以不传）；响应新增 `model` / `record_id` / `video_key` / `cached` 与 `items`（改写后的绝对时间）。
- 插件控制台 `__coachRecalibrate()`：忽略已有记录，重新录 180 秒校准（换了清晰度 / 片源时用）。

### 修复

- 重复对齐不再叠加偏移：重算一律从 `*_aligned.srt` 剥回的原始字幕出发，前端改为按 `items` 的绝对时间覆盖本地句子，而不是再算一遍映射。
- 同一部片的多个计划共用一条记录时，各自的原始时间按 `plan_id` 分开存；旧库没有基线时用仿射逆变换把当前时间反推回原始时间。
- ffmpeg 查找增加 `/opt/homebrew/bin`、`/usr/local/bin`：launchd 启动的进程拿不到 shell 的 PATH，以前明明装了 Homebrew ffmpeg 仍会退回 `imageio-ffmpeg`。

### 安装

- README / `docs/install.md` 的安装章节补上 ffmpeg（`brew install ffmpeg` / `winget install Gyan.FFmpeg` / 静态包兜底）与 `faster-whisper`；`scripts/setup.sh` / `setup.ps1` 会顺手装 faster-whisper（失败不阻断）、并提示 ffmpeg 是否就位。

## [Unreleased]

### 版本

- 插件 `manifest.json`：`0.5.0` → `0.6.0`（与后端 `recommended_extension_version` 对齐，有单测约束）。

### 新增
- 字幕音频对齐（ASR 对齐）：插件在会话开始后用 `tabCapture` + offscreen 文档录当前标签页 180 秒声音，`POST /subtitles/align` 上传；后端先 ffmpeg 转 16kHz wav，再出词级时间戳，把 SRT 文本与 ASR 词序列做带状 DP 对齐，鲁棒拟合分段仿射映射后重写 SRT 与 `plan_items` 时间戳。
- 识别引擎三选一（`VOCAB_ASR_ENGINE`）：本地 faster-whisper（默认，不需要任何云权限、词级时间戳）、方舟音频模型按静音分块转写（复用已有 Key）、火山录音文件极速识别（需开通 `volc.bigasr.auc_turbo`）；`auto` 按「whisper 装了 → 有方舟 Key → 有火山 Key」的顺序挑，识别结果里的 `engine` 字段标明实际用的哪个。
- ffmpeg 免安装：PATH 里没有 ffmpeg 时自动用 `imageio-ffmpeg` 自带的二进制（已加进 requirements），转码和静音检测都走同一个入口。
- 选错集自动识别：token 匹配率过低或锚点不足时拒绝改写并返回 422，不再把错误时间轴硬套上去；响应里带分段映射 `pieces`，插件本地缓存的句子按同一映射即时生效，不用等下次进页面。
- 句子级记忆曲线（FSRS-lite）：`app/learning/fsrs.py` + `sentence_reviews` 表（`(user_id, english_norm)` 唯一）。每次跟读后按分数更新稳定度 / 难度 / 到期时间，通过与否都写；`/plans/next` 与 `/plans/{id}/start` 把到期句标成 `is_review`，插件显示淡紫「复习」徽标并改说「这句我们之前学过，还记得吗？」。
- 到点收尾小结：`GET /sessions/{id}/summary` 返回今天这一段的句子、分数、均分与到期句数，收尾卡逐行渲染，点一行重听那句。
- 家长周报：`GET /profiles/{id}/report?days=7|14|30` 给时长、句数、均分、每天明细、常错的重点词，以及**按下周到期的记忆曲线算出的每天复习量 + 新句预算**；设置页可生成并一键复制 Markdown。
- `POST /sessions/{id}/watched`：到点收尾先报「今天陪着看了多久」（只增不减），家长直接关标签页也不让周报时长变 0。
- 今日时长：每次进播放页先弹配置卡（学习者 + 20/30/45/60/90/120 分钟），后端按 `duration_minutes` 算今天这一段的时间窗，窗口外的句子不触发学习。
- 续播：`/plans/next` 返回 `resume_ms` / `pending`，插件自动把进度条挪到上次没学完的那句。
- 到点收尾：播到窗口末尾自动暂停 + 收尾卡片，「再看 15 分钟」调 `POST /sessions/{id}/window` 延窗。
- 多学习者档案：`users` 表加 `age` / `english_level`，新增 `/profiles` CRUD 与 `X-Profile-Id` 请求头隔离；计划、会话、学习记录、记忆全部按档案分开。
- 插件首次使用强制建档（全屏「先认识一下」卡片：昵称 / 年龄 / 4 档英语水平），多档案时问「今天是谁来学？」；重写设置页管理档案与 API 地址。
- 排课参考档案：ReAct system prompt 带昵称 / 年龄 / 自评水平 / 目标句长；前 5 次跟读按自评水平起步，之后按表现校准。
- 字幕侦察 Agent（`subtitle-scout`）：主字幕源拿不到中英对照时，由方舟 Managed Agents 去公开字幕站找候选直链，后端自己下载校验；候选缓存 7 天。
- 字幕下载支持 `.zip` / `.srt.gz`（只取压缩包里最大的 `.srt`），中文 SRT 兼容 GBK。
- 中英分轨自动合并：只有中文轨和英文轨时按时间轴双指针对齐，写成 `<片名>_merged.srt`。
- 每天新句预算改成可配：档案级 `users.new_per_day`（`PATCH /profiles/{id}` 改，`0` / null = 交回自动），设置页周报区块直接有「每天新句」输入框与保存按钮，改完下周复习计划立刻按新值排。
- 字幕只有英文也能学：主字幕源没有中文时不再直接失败——挑最可信的英文字幕，中文释义在选句后由模型批量补（`llm.translate_lines`，40 句一批，失败批次跳过），trace 记 `english_only` / `translate`。
- 按视频时长挑字幕：插件生成计划时把当前播放器的时长传成 `duration_seconds`，字幕按「实际时长最接近」排序；字幕比视频长（两集连播的字幕配 22 分钟单集）时只保留视频之内的 cue，时间轴不动，不会选出还没演到的句子。
- 版本对齐：`GET /version` 返回后端版本、插件最低 / 推荐版本；插件进播放页先比对，落后到最低版本以下就全屏拦下并给 `chrome://extensions` 入口与三步操作说明，落后于推荐版本只在头部提示。
- `scripts/create_subtitle_agent.py`；`setup.sh` / `setup.ps1` 增加 `--with-agent` / `--with-subtitle-agent` / `--with-agents`（PS：`-WithAgent` 等）。

### 修复
- 「没匹配到学习计划」只能干瞪眼：插件现在会带上「生成学习计划」按钮，现场调 `/plans/generate`（搜片 → 找字幕 → 选句），生成完直接进时长卡片；以前界面里根本没有生成入口，只有匹配已有计划。
- 平台页面标题被整段当片名：「老友记第一季\n电视剧\n1994/豆瓣高分」这类 og:title 先按行剥掉类型 / 年份 / 评分 / 导航，再交给后端。
- 字幕搜索对带后缀的片名 0 结果：`search_titles` 改为逐级降级（原串 → 去类型年份 → 再去季集），「老友记第一季-电视剧」现在能搜到 Friends；`episode/series` 归一化为 `tv`，不再对 `/titles/episode/{id}` 打 404。
- 字幕源只有「中文一条、英文一条」时不合并：新增同集配对（SxxEyy 一致）后按时间轴合并，电影不限集号。
- 剧集被同名电影顶替：搜到剧集时禁止用另一部同名电影的 tmdb_id 出计划（老友记 第一季 ≠ 老友记重聚特辑），避免时间轴对不上还照常选句。
- 生成失败只说「Agent 未选出句子」：现在把 trace 里的真实原因透出来（哪一步、什么原因），插件原样显示。
- 周报「时长」口径：以前只累加跟读的几十秒（`attempt.study_ms`），看起来像没学；现在按家长设定的窗口时长落库（`watched` / `end` 两条路径都取值较大者）。
- 收尾卡副标题以前读 `state.items` 里 `done` 的数量，显示「学到 0 句」而清单里有两句；改为读 summary 的 `learned`。
- 选人卡片以前没有出口：现在有「先不选 / 今天先不学」按钮、`Esc`、点遮罩三种关法；关掉后页面不锁死，面板留一个「选学习者」入口。
- 「切换学习者」里点「先不选」退回时长卡片而不是空等，可以反复来回。

### 文档

- 新增 `DISCLAIMER.md`：个人学习用途、行为归属（抓字幕 / 操控播放 / 调模型 / 存数据均由使用者本人实施）、版权与平台协议边界、无担保与责任限制；README 顶部加醒目风险提示，安装前提示「继续即视为接受」。
- 仓库不再内置受版权保护的完整字幕文件（原 `subtitles/zootopia_2016_bilingual.srt` 移出版本库，`.gitignore` 改为全部忽略），`subtitles/README.md` 说明如何自备字幕与版权边界。

### 变更
- 下周复习计划从**明天**起排 7 天（`next_week[0]` 是明天），今天的逾期句统一并入第一格，不会因为「今天已过」而消失。
- 新句预算不再写死：优先用家长在档案里设定的 `new_per_day`；没设定时取近 14 天每天新学句数的平均值，clamp 到 3–10，无历史默认 5。周报 `next_week` 与 `note` 文案会区分「家长设定 / 按最近速度自动算」。
- `content.js` 的 `tick()` 在拖动进度条后按新位置重算「已放过去」，拖回去重看不再永久跳过句子。
- e2e 增加「每次进片弹配置 / 时间窗 chip / 自动续播 / 到点收尾 / 再看 15 分钟」五条断言，假视频按 20 分钟窗口加长。
- 第一个档案创建时自动认领 `user_id IS NULL` 的历史计划与会话，升级不掉进度。
- `POST /plans/{id}/start` 增加属主校验：带别的档案的 id 开课返回 404。
- e2e 支持 `--api` 注入 `apiBase`，可在非 8000 端口的测试库上跑完整流程，并覆盖建档 → 收起 → 显示昵称。
- `_looks_bilingual` 收紧为「中英两侧都要有足够行数」，英文单轨或中文单轨不再算中英对照。
- MA 建会话支持指定 agent / 环境，不再写死教练 agent。

### 文档
- 新增 `docs/install.md`：前置条件、方舟 API Key、macOS / Windows 分步安装、日常使用、验证清单。
- 新增一键准备脚本 `scripts/setup.sh` / `setup.ps1`、`scripts/dev.ps1`。
- 配置与架构文档补齐两个 agent 的分工与字幕兜底数据流。

### 计划中
- M1 多站点：播放器适配器（腾讯视频 / B 站 / YouTube），见 `docs/roadmap.md`
- M2 记忆曲线第二步：`/plans/next` 按 70/30 比例混入复习、跨影片句子的时间轴重匹配、词级联动
- M3 离线模式、家长周报导出 CSV
- M4 GitHub Actions 与 Release 打包

## [0.3.0] - 2026-12-05

### 新增
- 「看电影学英语」完整链路：ReAct 生成计划、句尾暂停、单词 + 整句跟读、语音评分、学习记忆。
- Managed Agents 学习教练：`next_action`（补词 / 重来 / 过关）决策；超时自动退回纯音频打分。
- 字幕偏移自动校准（扫画面字幕估偏移，中位数收敛，手动校准后锁定）。
- 会话自愈：会话行丢失时按 `plan_item_id` 补建，并用同一段录音补提交。
- 释义口径升级：优先片方字幕，字面直译会荒唐时补 `literal` / `movie_note`。
- 贾维斯式光球四态：等待 / 运算（顺时针进度环）/ 讲解 / 收听（∞ 双纽线）。
- 未匹配影片时的「刷新片名，重新识别」。

### 变更
- 暂停时机由「句首」改为「句尾 + 0.35s 尾音」：先听完原声再学，不再拦腰截断。
- 整句最多两遍（无效录音不占次数），学完自动跳回句首重放原声。
- 面板不再显示「下一句还有 N 秒开始」，播放中只留光球。
- 光球放大到面板一半宽并居中，粒子分三层。

### 修复
- 片名识别过早导致匹配到「爱奇艺 / 正版视频」。
- 第二遍改进后不自动开始录音。
- 单词释义多义项堆叠、过渡话术啰嗦。
- 评分慢（推理模式未关闭）。

## [0.2.0] - 2026-12-04

### 新增
- 学习计划与会话 API（`/plans/*`、`/sessions/*`），Chrome MV3 插件 v0.1。
- 字幕搜索 / 下载 / 解析（The Subtitle Database）。
- self-host worker：学习事件异步落盘。

## [0.1.0] - 2026-12-03

### 新增
- 词级 SRS：词库、记忆状态、到期复习、统计。
- 台词分析（API1）、语音评估与释义（API2）、对错归因记录（API3）。
- 双模型配置：文本 + 音频模态直连。
