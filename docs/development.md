# 开发

## 环境

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # 填 VOCAB_LLM_API_KEY（只有真实调模型时才需要）
```

跑测试不需要 Key：`tests/conftest.py` 会把模型调用全部 mock。

## 目录约定

- 路由在 `app/routers/`，一个领域一个文件，`APIRouter(prefix=..., tags=[...])`。
- 学习相关的纯逻辑放 `app/learning/`（`profile.py` 画像、`levels.py` 释义、`validity.py` 有效性），路由只做编排。
- 所有模型调用走 `app/llm.py`，不要在路由里直接 `httpx`。
- 插件所有后端请求走 `background.js`，不要在 `content.js` 里直接 fetch 本机端口。

## 启动

```bash
./scripts/dev.sh          # 默认 8000，会先 kill 端口占用
./scripts/dev.sh 8100     # 换端口（记得同步插件选项）
```

改完后端代码必须重启（uvicorn 没开 reload）。`service.sh restart` 在 launchd 未注册时会失败，此时用 `lsof -ti tcp:8000 | xargs kill -9` 再前台启动。

## 测试

```bash
pytest -q                        # 7 个用例：计划、会话、SRS、降级
pytest -q -k session             # 只跑会话相关
```

插件 e2e：

```bash
pip install playwright && playwright install chromium
python scripts/e2e_extension.py --movie 疯狂动物城
```

脚本用 Playwright 起一个假的 iqiyi 页面（带可 seek 的静音音轨），加载 `extension/`，覆盖：画像读取 → 计划匹配 → 面板布局（视频右边缘 + 12px = 面板左边缘）→ 到句尾暂停 → 卡片 → 录音 → 评分 → 历史记录。截图写到 `data/e2e_extension.png`。

## 测试数据清理

e2e 会真写库，跑完清理（保留计划与释义缓存）：

```bash
sqlite3 data/vocab.db "DELETE FROM learning_memories; DELETE FROM study_events; DELETE FROM study_sessions; \
UPDATE plan_items SET attempts=0, best_score=0, done=0; UPDATE learning_plans SET status='ready';"
```

## 调试

| 手段 | 用途 |
|---|---|
| `window.__coachDebug()` | 页面上打印视频状态、句子数、当前触发情况、session |
| `host.dataset.debug` | 每 500ms 更新的 JSON（`t` / `prev` / `next` / `offset` / `orb` 等） |
| `host.dataset.orb` | 当前光球状态（`idle` / `thinking` / `speaking` / `listening`） |
| `host.dataset.speech` | 最近一次朗读的文本与耗时 |
| `dispatchEvent(new CustomEvent('coach-set-orb', {detail:'thinking'}))` | 强制切换光球状态，截图/调样式用 |
| `/tmp/ai-coach.log` | launchd / nohup 启动时的后端日志 |
| `/health` | 模型名、worker 队列 |

e2e 想喂固定音频，可以用 Chromium 的假麦克风：

```bash
--use-file-for-fake-audio-capture=/tmp/mic_wrong.wav
```

配合临时把有效性判断放宽（改完记得改回来），可以稳定复现「两遍都没过」的路径。

## 提交约定

- 一个提交做一件事，信息用祈使句：`学完一句后跳回句首重放电影原声`。
- 改了行为就同步 `README.md` 或对应 `docs/*.md`。
- 提交前：`pytest -q` + `node --check extension/content.js` +（涉及 UI 时）跑一次 e2e。

## 版本号

- 后端：`app/main.py` 的 `FastAPI(version=...)`
- 插件：`extension/manifest.json` 的 `version`

两者不要求同步，但发版时都要动，并在 `CHANGELOG.md` 记一条。
