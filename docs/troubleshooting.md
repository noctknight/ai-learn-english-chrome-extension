# 排错

下面每一条都是实际踩过并确认过原因的。

## 面板不出现 / 不暂停

1. `curl -s http://127.0.0.1:8000/health` —— 后端没起，面板会显示「连不上本地服务」，点「刷新片名，重新识别」重试。
2. 页面是不是爱奇艺播放页？插件只注入 `*://*.iqiyi.com/*`。
3. 插件有没有刷新？改过 `content.js` 要在 `chrome://extensions` 点重新加载，再刷新播放页。
4. 控制台跑 `__coachDebug()`：`videos: 0` 说明还没拿到 `<video>`（广告、播放器未初始化）；`items: 0` 说明计划没加载。
5. 面板要等画面真出帧才显示（最多 8 秒），广告阶段不会出现。

## 识别到的片名是「爱奇艺」「正版视频」

插件会等 `videoWidth > 0` 再读标题，并过滤营销词；个别页面标题一直不更新时：

- 点面板「换一部片」手输正确片名重新匹配；
- 或点「刷新片名，重新识别」再读一次。

## 字幕对不上画面

字幕对齐是「录一段标签页声音 → 本地 whisper 转写 → 与字幕文本做序列对齐 → 按拟合出的偏移重写时间轴」，所以先分两种情况：

1. **面板提示「字幕沿用 xx 的校准」但画面还是不对** —— 说明这一集量的偏移不合适（常见于换了清晰度、换了片源，或上次录的时候音轨是配音版）。控制台执行 `__coachRecalibrate()` 重新录一遍；不想保留旧记录也可以 `curl -X POST http://127.0.0.1:8000/subtitles/alignment/reset -F plan_id=<id> -F video_url=<当前页面地址> -F all_models=true`，会把时间轴恢复成原始字幕。
2. **一直没弹校准提示** —— 看日志 `/tmp/ai-coach.log`：
   - `没有可用的语音识别引擎`：`./.venv/bin/pip install faster-whisper`，或 `.env` 里设 `VOCAB_ASR_ENGINE=ark`；
   - `找不到 ffmpeg`：`brew install ffmpeg`，或 `pip install imageio-ffmpeg`（后端会自动用它的二进制）；
   - `字幕和当前视频不是同一集`（HTTP 422）：片子对上了但字幕集数错，换字幕源 / 重新生成计划；
   - 状态全是 `whisper` 但 60 秒以上没返回：正常，`tiny.en` 大约 2 倍实时，180 秒录音要 80~90 秒。

已经量过的片子可以直接看记录，不用猜：

```bash
curl -s "http://127.0.0.1:8000/subtitles/alignments?limit=5" | python3 -m json.tool
```

`offset_ms` 是单段映射时的整体平移量（正数 = 字幕要往后推），`model` 说明用的是哪个模型文件，`applied_count` 是后来复用了几次。

## 暂停点偏早/偏晚

字幕版本和片源不匹配。两种处理：

- 手动：面板上「提前 0.5s / 延后 0.5s」，调一次就锁住（`manual:<planId>=1`），自动校准不再覆盖。
- 自动：播放中插件扫画面字幕，攒 3 句样本取中位数、偏差 ≥ 0.7s 才写入。一直找不到字幕会退避到 2 秒一扫，属正常。

## 评分很慢（几十秒）

音频模型默认是推理模式，会先写一大段 `reasoning_content` 再回答，3 秒的活能拖到 70 秒。调用时要带 `"thinking": {"type": "disabled"}`（已在 `app/llm.py` 里处理）。若自己改过调用参数，检查这一项。

## 「评分失败：会话不存在」

库被清过（重置进度、换库），插件还在用旧 `session_id`。后端会按 `plan_item_id` 补建会话并在响应里回传新的 `session_id`，插件用同一段录音补提交一次。如果连补建都失败，说明计划项也没了，需要重新生成计划。

## TTS 没声音

方舟 `/audio/speech` 在当前账号下对所有 voice 返回 404，所以 TTS 走浏览器 `speechSynthesis`：

- 系统没装对应语言 voice 时插件会静默跳过（不硬用英文 voice 读中文）；
- macOS 可在「系统设置 → 辅助功能 → 朗读内容 → 系统声音」里下载中文/英文音色；
- 浏览器标签页被静音也会没声音。

## Managed Agents 报 400

MA 的 `user.message` 只收文本内容块，`input_audio` / `audio` 三种写法都返回 400。音频理解必须走 `/chat/completions`，MA 只做「下一步怎么办」的决策。另外 MA 会话必须带 `environment_id`，没有就先跑 `scripts/create_agent.py`。

## `launchctl bootstrap` 报 I/O error 5

当前 shell 拿不到 GUI domain（常见于被托管/沙箱化的环境）。改用：

```bash
nohup ./.venv/bin/python -m uvicorn app.main:app --port 8000 > /tmp/ai-coach.log 2>&1 &
```

或在自己登录的图形终端里跑 `./scripts/service.sh install`。

## 改完代码没生效

- 后端：`scripts/dev.sh` 会先 kill 端口；`service.sh restart` 在 launchd 未注册时会失败，手动 `lsof -ti tcp:8000 | xargs kill -9` 再启动。
- 插件：一定要在 `chrome://extensions` 重新加载，再刷新页面（content script 不会热更新）。

## 学过的句子又出现了

- 同一部片有多个同名计划（早期测试留下的），插件匹配到的是另一份。查一下：

```sql
SELECT id, title, status, item_count FROM learning_plans;
```

- 或 `plan_items.done` 被清理过（重置脚本会把它归零，属于预期）。

## 字幕下载失败

`VOCAB_SUBTITLE_API_BASE` 默认 `https://api.thesubtitledb.org`。网络不通、片名没有对应条目、或该片没有中英字幕都会失败。可以手动把 SRT 放进 `subtitles/` 并在 `learning_plans.subtitle_path` 指向它，再重新生成计划。

## 磁盘与隐私

- 所有数据在 `data/` 与 `subtitles/`，删掉即可清空；`.env` 含 API Key，已在 `.gitignore` 里。
- 事件流水是追加写的 JSONL，长期使用会变大，可定期 `rm data/events/*.jsonl`。
