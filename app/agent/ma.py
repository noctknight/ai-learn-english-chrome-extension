"""方舟 Managed Agents（MA）客户端。

MA 的调用是「会话 + 事件流」三步：
    POST /sessions                       建会话（必须带 environment_id）
    GET  /sessions/{id}/events/stream    先订阅 SSE，等 event: ready
    POST /sessions/{id}/events           发一条 user.message，读流到 session 空闲

这里把它包成一次同步的 `turn(text) -> 回复文本`，音频理解仍走 /chat/completions
（MA 的 user.message 只接受文本内容块，实测 input_audio 返回 400）。
"""
import json
import threading
import time

import httpx

from ..config import settings

_lock = threading.Lock()
_state = {"env_id": "", "env_at": 0.0}

_READY_MARKS = ("event: ready", ": ready", '"ready"')
_IDLE_MARKS = ("session.thread_status_idle", "session.status_idle", "session.status_terminated")


def _base() -> str:
    return (settings.agent_base_url or settings.llm_base_url).rstrip("/")


def _headers() -> dict:
    key = settings.agent_api_key or settings.llm_api_key
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def enabled() -> bool:
    return bool(settings.agent_id and (settings.agent_api_key or settings.llm_api_key))


def ensure_environment() -> str:
    """沙箱环境建一次就复用，id 缓存在进程内。"""
    if settings.agent_env_id:
        return settings.agent_env_id
    with _lock:
        if _state["env_id"] and time.time() - _state["env_at"] < 3600:
            return _state["env_id"]
        payload = {
            "name": "movie-english-env",
            "config": {"type": "cloud", "networking": {"type": "unrestricted"}},
        }
        with httpx.Client(timeout=90) as client:
            resp = client.post(_base() + "/environments", headers=_headers(), json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"创建 MA 环境失败 HTTP {resp.status_code}: {resp.text[:200]}")
        env_id = resp.json().get("id", "")
        if not env_id:
            raise RuntimeError("创建 MA 环境未返回 id")
        _state.update({"env_id": env_id, "env_at": time.time()})
        return env_id


def create_session(title: str = "movie-english", agent_id: str | None = None,
                   env_id: str | None = None) -> str:
    payload = {
        "agent": {"id": agent_id or settings.agent_id},
        "environment_id": env_id or ensure_environment(),
        "title": title,
    }
    with httpx.Client(timeout=90) as client:
        resp = client.post(_base() + "/sessions", headers=_headers(), json=payload)
    if resp.status_code >= 400:
        raise RuntimeError(f"创建 MA 会话失败 HTTP {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    sid = data.get("id") or data.get("session_id") or ""
    if not sid:
        raise RuntimeError("创建 MA 会话未返回 id")
    return sid


def turn(session_id: str, text: str, timeout: float | None = None) -> str:
    """在已有会话里发一轮消息，返回 agent 的文本回复（合并多个文本块）。"""
    base = _base()
    deadline = time.time() + (timeout or settings.llm_timeout_seconds)
    parts: list[str] = []
    ready = False
    with httpx.Client(timeout=httpx.Timeout(30.0, read=timeout or 120.0)) as client:
        with client.stream("GET", f"{base}/sessions/{session_id}/events/stream", headers=_headers()) as stream:
            if stream.status_code >= 400:
                raise RuntimeError(f"订阅 MA 事件流失败 HTTP {stream.status_code}")
            for line in stream.iter_lines():
                if time.time() > deadline:
                    raise TimeoutError("MA 会话超时")
                if not ready:
                    if any(mark in line for mark in _READY_MARKS):
                        ready = True
                        resp = httpx.post(
                            f"{base}/sessions/{session_id}/events",
                            headers=_headers(),
                            json={"events": [{"type": "user.message", "content": [{"type": "text", "text": text}]}]},
                            timeout=60,
                        )
                        if resp.status_code >= 400:
                            raise RuntimeError(f"发送 MA 消息失败 HTTP {resp.status_code}: {resp.text[:200]}")
                    continue
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                try:
                    event = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                etype = event.get("type", "")
                if etype == "agent.message":
                    for block in event.get("content") or []:
                        if block.get("type") == "text" and block.get("text"):
                            parts.append(block["text"])
                elif etype.startswith("span.") and event.get("is_error"):
                    raise RuntimeError(f"MA 模型调用出错：{json.dumps(event)[:200]}")
                if any(mark in raw for mark in _IDLE_MARKS):
                    break
    return "".join(parts).strip()
