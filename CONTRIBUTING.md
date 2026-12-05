# 贡献指南

先谢谢你想改这个项目。它是给小朋友用的，改动请优先考虑「操作步骤少、话说得清楚、打断观影少」。

## 提 Issue

- 报 bug 请带上：系统与 Chrome 版本、后端 `/health` 输出、页面控制台 `__coachDebug()` 的返回、复现步骤。
- 涉及暂停时间不对的，请附「视频当前时间 / 句子 start_ms / end_ms」三个数，不然很难判断是字幕偏移还是触发逻辑。
- 不要贴 API Key、Cookies、完整录音文件。

## 提 PR

1. Fork → 建分支（`feat/xxx`、`fix/xxx`）；
2. 一个 PR 只做一件事，改动面越小越好合；
3. 提交信息用祈使句，说清「改了什么」，例如 `学完一句后跳回句首重放电影原声`；
4. 改到行为（暂停时机、评分门槛、界面流程）时，同步更新 `README.md` 或 `docs/`；
5. 提交前自检：

```bash
pytest -q
node --check extension/content.js
python scripts/e2e_extension.py --movie 疯狂动物城   # 涉及插件时
```

6. 测试会写库，跑完清理：

```bash
sqlite3 data/vocab.db "DELETE FROM learning_memories; DELETE FROM study_events; DELETE FROM study_sessions; \
UPDATE plan_items SET attempts=0, best_score=0, done=0; UPDATE learning_plans SET status='ready';"
```

## 代码约定

- Python：3.12 类型注解，路由只做编排，模型调用统一在 `app/llm.py`，学习逻辑放 `app/learning/`。
- 插件：`content.js` 是一个 IIFE，UI 在 Shadow DOM 里，节点用 `$ = (id) => shadow.getElementById(id)`；后端请求一律走 `background.js`。
- 中文字串直接写中文，不引入 i18n 层（当前只有中文界面）。
- 不新增前端框架、不引入打包步骤：插件保持「加载已解压目录即可用」。

## 不做的事

- 不内置影片、不内置字幕文件（版权）。
- 不做账号体系与云同步（local-first 是设计前提）。
- 不在插件里执行系统命令（MV3 也没有这个能力）。

## 许可

提交 PR 即表示同意以 [MIT License](LICENSE) 授权你的贡献。
