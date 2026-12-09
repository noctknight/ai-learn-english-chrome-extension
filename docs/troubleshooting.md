# 排错

下面每一条都是实际踩过并确认过原因的。

端口不是固定的 8000，先拿到当前端口再排查：

```bash
PORT=$(./.venv/bin/python -m app.serve --print-port)   # 没配过就随机挑一个并保存
echo $PORT; curl -s http://127.0.0.1:$PORT/health
```

Windows：`.\scripts\service.ps1 status` 会直接打印端口和健康检查结果。

## 插件报「没找到本地服务」

- 后端没起：`.\scripts\dev.ps1`（Win）或 `./scripts/dev.sh`（mac/Linux），`curl` 一下 `/health` 应该返回 `"service": "ai-english-coach"`。
- 后端换了端口：配置在 `~/.ai-english-coach/config.json`（Windows 在 `%USERPROFILE%\.ai-english-coach\config.json`），插件只扫 10000-10049。若你把端口改到区间外，得在选项页手填地址，或把 `VOCAB_PORT_BAND` 与 `extension/background.js` 的 `PORT_BAND` 一起改。
- 插件里手填过旧地址：选项页点「自动检测」，或清空输入框保存后回到自动发现。
- 配置文件被删了：下次启动会重新挑端口，插件下次打开选项页/刷新页面时会自动重扫（旧标签页里先点面板的「刷新片名」触发重连）。

## 再启动报「已经有本项目的后端在跑」

说明配置文件里的端口上正跑着同一个后端（常见于 launchd / `service.ps1` 已经常驻，又手动跑了一次 `dev.sh`）。要重启就走重启命令，别硬起第二个：

```bash
./scripts/service.sh restart      # macOS
```
```powershell
.\scripts\service.ps1 restart    # Windows
```

真要换端口：删配置文件让下次重新挑，或 `./scripts/dev.sh 10020` 显式指定。

## 端口被占 / 起不来

- 显式指定端口（`dev.sh 10020` / `VOCAB_PORT=10020`）被占用时**不会**偷偷换端口，会直接打印 `[x] ... 已被占用` 并退出。换一个，或让脚本自己挑（不带参数）。
- 随机挑端口失败（区间里 50 个全被占）：`VOCAB_PORT_BAND=20000-20049` 换一段，同时改插件里的 `PORT_BAND`。

## Windows 常驻没起来

1. `.\scripts\service.ps1 status` 看有没有 PID 和健康返回；
2. 没进程就看日志：`type $env:USERPROFILE\.ai-english-coach\server.log`；
3. 自启项是「启动」文件夹里的 `AIEnglishCoach.vbs`（`Win+R` → `shell:startup` 打开确认），被杀软拦掉的话改用任务计划程序；
4. 重装：`.\scripts\service.ps1 uninstall` 再 `install`。

## Edge 里功能少一块（字幕校准被跳过）

Edge 109+ 的 `chrome.tabCapture` / `chrome.offscreen` 与 Chrome 一致，字幕音频校准正常。老版本 Edge 缺 offscreen，插件会返回「当前浏览器不支持标签页录音，跳过字幕校准（不影响正常学习）」——升级浏览器即可，跟读打分/学习流程不受影响。安装姿势见 `docs/install.md` 第 6 节（`edge://extensions` → 开发人员模式 → 加载解压缩的扩展）。

## 面板不出现 / 不暂停

1. `curl -s http://127.0.0.1:$PORT/health` —— 后端没起，面板会显示「连不上本地服务」，点「刷新片名，重新识别」重试。
2. 页面是不是爱奇艺播放页？插件只注入 `*://*.iqiyi.com/*`。
3. 插件有没有刷新？改过 `content.js` 要在扩展管理页（Chrome `chrome://extensions` / Edge `edge://extensions`）点重新加载，再刷新播放页。
4. 控制台跑 `__coachDebug()`：`videos: 0` 说明还没拿到 `<video>`（广告、播放器未初始化）；`items: 0` 说明计划没加载。
5. 面板要等画面真出帧才显示（最多 8 秒），广告阶段不会出现。

## 识别到的片名是「爱奇艺」「正版视频」

插件会等 `videoWidth > 0` 再读标题，并过滤营销词；个别页面标题一直不更新时：

- 点面板「换一部片」手输正确片名重新匹配；
- 或点「刷新片名，重新识别」再读一次。

## 字幕对不上画面

字幕对齐是「录一段标签页声音 → 本地 whisper 转写 → 与字幕文本做序列对齐 → 按拟合出的偏移重写时间轴」，所以先分两种情况：

1. **面板提示「字幕沿用 xx 的校准」但画面还是不对** —— 说明这一集量的偏移不合适（常见于换了清晰度、换了片源，或上次录的时候音轨是配音版）。控制台执行 `__coachRecalibrate()` 重新录一遍；不想保留旧记录也可以 `curl -X POST http://127.0.0.1:$PORT/subtitles/alignment/reset -F plan_id=<id> -F video_url=<当前页面地址> -F all_models=true`，会把时间轴恢复成原始字幕。
2. **一直没弹校准提示** —— 看日志 `/tmp/ai-coach.log`：
   - `没有可用的语音识别引擎`：`./.venv/bin/pip install faster-whisper`，或 `.env` 里设 `VOCAB_ASR_ENGINE=ark`；
   - `找不到 ffmpeg`：`brew install ffmpeg`，或 `pip install imageio-ffmpeg`（后端会自动用它的二进制）；
   - `字幕和当前视频不是同一集`（HTTP 422）：片子对上了但字幕集数错，换字幕源 / 重新生成计划；
   - 状态全是 `whisper` 但 60 秒以上没返回：正常，`tiny.en` 大约 2 倍实时，180 秒录音要 80~90 秒。

已经量过的片子可以直接看记录，不用猜：

```bash
curl -s "http://127.0.0.1:$PORT/subtitles/alignments?limit=5" | python3 -m json.tool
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

`./scripts/service.sh install` 现在会自动退回 `launchctl load -w`（同一个 plist，照样开机自启），不用手动处理；真起不来再前台顶一下：

```bash
nohup ./.venv/bin/python -m app.serve > /tmp/ai-coach.log 2>&1 &
```

## 改完代码没生效

- 后端：`scripts/dev.sh` 会先 kill 端口；`service.sh restart` 在 launchd 未注册时会失败，手动 `lsof -ti tcp:$PORT | xargs kill -9` 再启动。
- 插件：一定要在扩展管理页重新加载，再刷新页面（content script 不会热更新）。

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
