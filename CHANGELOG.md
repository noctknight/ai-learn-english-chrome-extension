# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [SemVer](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### 新增
- 多学习者档案：`users` 表加 `age` / `english_level`，新增 `/profiles` CRUD 与 `X-Profile-Id` 请求头隔离；计划、会话、学习记录、记忆全部按档案分开。
- 插件首次使用强制建档（全屏「先认识一下」卡片：昵称 / 年龄 / 4 档英语水平），多档案时问「今天是谁来学？」；重写设置页管理档案与 API 地址。
- 排课参考档案：ReAct system prompt 带昵称 / 年龄 / 自评水平 / 目标句长；前 5 次跟读按自评水平起步，之后按表现校准。
- 字幕侦察 Agent（`subtitle-scout`）：主字幕源拿不到中英对照时，由方舟 Managed Agents 去公开字幕站找候选直链，后端自己下载校验；候选缓存 7 天。
- 字幕下载支持 `.zip` / `.srt.gz`（只取压缩包里最大的 `.srt`），中文 SRT 兼容 GBK。
- 中英分轨自动合并：只有中文轨和英文轨时按时间轴双指针对齐，写成 `<片名>_merged.srt`。
- `scripts/create_subtitle_agent.py`；`setup.sh` / `setup.ps1` 增加 `--with-agent` / `--with-subtitle-agent` / `--with-agents`（PS：`-WithAgent` 等）。

### 变更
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
- M2 记忆曲线：FSRS 句子复习队列，`/plans/next` 按 70/30 混入复习
- M3 家长周报、离线模式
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
