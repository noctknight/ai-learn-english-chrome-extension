#!/usr/bin/env python
"""在火山方舟 Managed Agents（MA）上注册「字幕侦察员」Agent。

它只做一件事：给一个片名，去公开字幕站点找**中英双语 SRT 直链**，返回 JSON 候选。
后端拿到候选后自己下载、校验、解析（agent 不传文件）。

用法：
    ./.venv/bin/python scripts/create_subtitle_agent.py            # 创建（已配置则跳过）
    ./.venv/bin/python scripts/create_subtitle_agent.py --force    # 重新创建一个新版本
    ./.venv/bin/python scripts/create_subtitle_agent.py --show     # 只看当前配置

创建成功后把 agent id 写进 .env 的 VOCAB_SUBTITLE_AGENT_ID，后端会在主字幕源失败时启用它。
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
from app.subtitles.scout import SYSTEM_PROMPT  # noqa: E402

BASE = settings.llm_base_url.rstrip("/")
KEY = settings.llm_api_key
ENV_FILE = ROOT / ".env"

AGENT_NAME = "subtitle-scout"


def auth_headers() -> dict:
    if not KEY:
        sys.exit("缺少 VOCAB_LLM_API_KEY，先在 .env 里配置")
    return {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}


def current_id() -> str:
    return settings.subtitle_agent_id or ""


def show() -> None:
    print(f"base_url : {BASE}")
    print(f"model    : {settings.chat_model}")
    print(f"agent_id : {current_id() or '（未创建）'}")
    print(f"env_id   : {settings.subtitle_agent_env_id or settings.agent_env_id or '（未创建）'}")


def create_agent() -> str:
    payload = {
        "name": AGENT_NAME,
        "base_agent": "ark_agent_preview",
        "model": {"id": settings.chat_model, "thinking": "disabled"},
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
    """字幕 agent 复用教练 agent 的云沙箱；都没有就建一个。"""
    if settings.subtitle_agent_env_id:
        print(f"复用环境：{settings.subtitle_agent_env_id}")
        return settings.subtitle_agent_env_id
    if settings.agent_env_id:
        print(f"复用教练 Agent 的环境：{settings.agent_env_id}")
        return settings.agent_env_id
    payload = {"name": "subtitle-env", "config": {"type": "cloud", "networking": {"type": "unrestricted"}}}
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
    pairs = [("VOCAB_SUBTITLE_AGENT_ID", agent_id)]
    if env_id:
        pairs.append(("VOCAB_SUBTITLE_AGENT_ENV_ID", env_id))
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
        print(f"已有字幕 Agent：{existing}（要重建加 --force）")
        show()
        return

    agent_id = create_agent()
    env_id = ensure_environment()
    write_env(agent_id, env_id)
    print("\n下一步：./scripts/service.sh restart 让后端读到 VOCAB_SUBTITLE_AGENT_ID")


if __name__ == "__main__":
    main()
