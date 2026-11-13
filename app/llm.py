"""大模型判断：跟读准确性（语音模态）+ 含义理解（文本）。

通过 OpenAI 兼容 Chat Completions 接口调用支持语音输入的多模态模型
（如 GPT-4o 音频输入、火山豆包等兼容服务）。
不做本地降级：缺少配置或调用失败时抛出 JudgeError，由路由层返回错误。
"""
import base64
import json

import httpx

from .config import settings


class JudgeError(RuntimeError):
    """大模型配置缺失或调用失败。"""


def _require_config() -> None:
    if not settings.llm_base_url or not settings.llm_api_key:
        raise JudgeError("LLM 未配置：请在 .env 中设置 VOCAB_LLM_BASE_URL 与 VOCAB_LLM_API_KEY")


def _chat_json(content: str | list[dict], system_prompt: str) -> dict:
    _require_config()
    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {settings.llm_api_key}", "Content-Type": "application/json"}
    payload = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content},
        ],
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }
    try:
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            raw = resp.json()["choices"][0]["message"]["content"]
        return json.loads(raw)
    except (httpx.HTTPError, KeyError, json.JSONDecodeError) as exc:
        raise JudgeError(f"大模型调用失败：{exc}") from exc


_SYSTEM = (
    "你是一名面向英语学习者（含 5-10 岁儿童）的老师，严格输出 JSON，"
    "字段固定为 score(0-100 整数)、passed(布尔)、feedback(简短中文，儿童也能听懂，先鼓励再指出问题)。"
)


def evaluate_pronunciation(target_text: str, audio_bytes: bytes, audio_format: str) -> dict:
    """把用户朗读音频直接送入多模态模型，判断发音/跟读是否准确。"""
    audio_b64 = base64.b64encode(audio_bytes).decode("ascii")
    content = [
        {
            "type": "text",
            "text": (
                f"目标台词：{target_text}\n"
                "附件是学习者朗读该台词的录音，请判断发音与跟读准确度，"
                "指出读错、漏读的词及明显发音问题，并给出 score。"
            ),
        },
        {
            "type": "input_audio",
            "input_audio": {"data": audio_b64, "format": audio_format},
        },
    ]
    result = _chat_json(content, _SYSTEM)
    return {
        "score": int(result["score"]),
        "passed": bool(result["passed"]),
        "feedback": str(result["feedback"]),
    }


def evaluate_meaning(word: str, reference_meaning: str, user_answer: str) -> dict:
    content = (
        f"单词：{word}\n参考释义：{reference_meaning}\n"
        f"学习者用中文解释或英文造句：{user_answer}\n请判断其是否正确理解该单词含义并给分。"
    )
    result = _chat_json(content, _SYSTEM)
    return {
        "score": int(result["score"]),
        "passed": bool(result["passed"]),
        "feedback": str(result["feedback"]),
    }
