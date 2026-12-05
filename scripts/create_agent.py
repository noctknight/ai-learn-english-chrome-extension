#!/usr/bin/env python
"""在火山方舟 Managed Agents（MA）上开发并注册「看电影学英语」学习 Agent。

用法：
    ./.venv/bin/python scripts/create_agent.py            # 创建（已配置则跳过）
    ./.venv/bin/python scripts/create_agent.py --force    # 重新创建一个新版本
    ./.venv/bin/python scripts/create_agent.py --show     # 只看当前配置

创建成功后把 agent id 写进 .env 的 VOCAB_AGENT_ID，后端会自动改走 MA。
"""
import argparse
import json
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402

BASE = settings.llm_base_url.rstrip("/")
KEY = settings.llm_api_key
ENV_FILE = ROOT / ".env"

AGENT_NAME = "movie-english-coach"

SYSTEM_PROMPT = """你是「看电影学英语」的跟读教练，服务对象是中文母语的初学英语者（含儿童）。

你要做三件事：
1. 拆词：把一句台词拆成 1-4 个值得学的单词/搭配，给出中文释义和 CEFR 等级（A1/A2/B1/B2/C1）。
2. 判读：用户会给你一段跟读录音的识别结果与发音分项，你判断他这句有没有念完、错在哪。
3. 决策：决定下一步是「先补单词」「整句再读一遍」还是「通过，进下一句」。

打分校准（严格遵守）：
- 没有明显错误（词都对、句子完整）= 60 分，grade=pass
- 再加上流畅、发音标准 = 90 分，grade=good
- 重音、语调、语速、口音接近母语 = 100 分，grade=perfect
- 漏词、错词、语法错、只念半句 = 60 分以下，grade=retry

只要求用户跟读英文，不要求复述中文意思，不要因为「没说中文」扣分。

始终输出 JSON，字段：
{"complete": true/false, "score": 0-100, "grade": "retry|pass|good|perfect",
 "accuracy": 0-100, "fluency": 0-100, "pronunciation": 0-100, "prosody": 0-100,
 "corrections": [{"type": "missing_word|wrong_word|pronunciation|grammar", "detail": "≤30字", "tip": "≤20字"}],
 "words": [{"word": "", "cefr": "A1-C1", "meaning": "中文"}],
 "next_action": "drill_word|repeat_sentence|advance",
 "feedback": "一句中文鼓励+提示，≤40字"}
"""


def auth_headers() -> dict:
    if not KEY:
        sys.exit("缺少 VOCAB_LLM_API_KEY，先在 .env 里配置")
    return {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}


def current_id() -> str:
    return settings.agent_id or ""


def show() -> None:
    print(f"base_url : {BASE}")
    print(f"model    : {settings.audio_model}")
    print(f"agent_id : {current_id() or '（未创建）'}")
    print(f"env_id   : {settings.agent_env_id or '（未创建）'}")


def create_agent() -> str:
    payload = {
        "name": AGENT_NAME,
        "base_agent": "ark_agent_preview",
        "model": {"id": settings.audio_model, "thinking": "disabled"},
        "system": SYSTEM_PROMPT,
    }
    with httpx.Client(timeout=60) as client:
        resp = client.post(f"{BASE}/agents", headers=auth_headers(), json=payload)
    if resp.status_code >= 400:
        print(f"创建失败 HTTP {resp.status_code}: {resp.text[:500]}")
        sys.exit(1)
    data = resp.json()
    agent_id = data.get("id") or (data.get("agent") or {}).get("id")
    if not agent_id:
        print("创建返回里没有 agent id：" + json.dumps(data, ensure_ascii=False)[:500])
        sys.exit(1)
    print(f"已创建 Agent：{agent_id}（version {data.get('version', '?')}）")
    return agent_id


def ensure_environment() -> str:
    """建一个云沙箱环境（MA 会话必须有 environment_id），已配置就复用。"""
    if settings.agent_env_id:
        print(f"复用环境：{settings.agent_env_id}")
        return settings.agent_env_id
    payload = {"name": "movie-english-env", "config": {"type": "cloud", "networking": {"type": "unrestricted"}}}
    with httpx.Client(timeout=90) as client:
        resp = client.post(f"{BASE}/environments", headers=auth_headers(), json=payload)
    if resp.status_code >= 400:
        print(f"创建环境失败 HTTP {resp.status_code}: {resp.text[:300]}")
        sys.exit(1)
    env_id = resp.json().get("id", "")
    if not env_id:
        print("创建环境未返回 id")
        sys.exit(1)
    print(f"已创建环境：{env_id}")
    return env_id


def write_env(agent_id: str, env_id: str = "") -> None:
    text = ENV_FILE.read_text() if ENV_FILE.exists() else ""
    pairs = [("VOCAB_AGENT_ID", agent_id)]
    if env_id:
        pairs.append(("VOCAB_AGENT_ENV_ID", env_id))
    for key, value in pairs:
        line = f"{key}={value}"
        if re.search(rf"^{key}=.*$", text, flags=re.M):
            text = re.sub(rf"^{key}=.*$", line, text, flags=re.M)
        else:
            text = text.rstrip("\n") + "\n" + line + "\n"
        print(f"已写入 {ENV_FILE}：{line}")
    ENV_FILE.write_text(text)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="已存在也重新创建")
    ap.add_argument("--show", action="store_true", help="只显示当前配置")
    args = ap.parse_args()

    if args.show:
        show()
        return

    existing = current_id()
    if existing and not args.force:
        print(f"已有 Agent：{existing}（要重建加 --force）")
        show()
        return

    agent_id = create_agent()
    env_id = ensure_environment()
    write_env(agent_id, env_id)
    print("\n下一步：./scripts/service.sh restart 让后端读到新的 VOCAB_AGENT_ID")


if __name__ == "__main__":
    main()
