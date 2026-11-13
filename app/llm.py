"""大模型判断：单条语音同时评估英文跟读与中文翻译。

通过火山引擎方舟（Ark）OpenAI 兼容 Chat Completions 接口，
把用户录音（含英文跟读 + 口头中文翻译）以 input_audio 多模态送入豆包模型。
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


def _chat_json(content: list[dict], system_prompt: str) -> dict:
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
    "你是一名面向英语学习者（含 5-10 岁儿童）的老师。用户的一条录音里包含两部分："
    "先朗读/跟读英文台词，随后口头说出自己想到的中文翻译，两部分的先后顺序可能不固定，"
    "也可能只说了其中一部分。请严格输出 JSON，结构固定为："
    "recognized_english(转写出的英文，没有则空字符串)、"
    "recognized_chinese(转写出的中文，没有则空字符串)、"
    "pronunciation(对象，含 score 0-100 整数、passed 布尔、feedback 简短中文)、"
    "meaning(对象，含 score 0-100 整数、passed 布尔、feedback 简短中文)、"
    "overall_feedback(简短中文，先鼓励再指出问题，儿童也能听懂)。"
    "缺少某一部分时，对应项判不通过并在 feedback 中说明。"
)


def evaluate_speech(target_text: str, reference_meaning: str,
                    audio_bytes: bytes, audio_format: str) -> dict:
    """从一条录音中分别判断英文跟读准确性与中文翻译/含义理解。"""
    audio_b64 = base64.b64encode(audio_bytes).decode("ascii")
    content = [
        {
            "type": "text",
            "text": (
                f"目标英文台词/单词：{target_text}\n参考释义：{reference_meaning}\n"
                "附件是用户的录音，请按系统约定的 JSON 结构分别评估英文跟读和中文翻译。"
            ),
        },
        {
            "type": "input_audio",
            "input_audio": {"data": audio_b64, "format": audio_format},
        },
    ]
    result = _chat_json(content, _SYSTEM)
    try:
        pronunciation = result["pronunciation"]
        meaning = result["meaning"]
        return {
            "recognized_english": str(result.get("recognized_english", "")),
            "recognized_chinese": str(result.get("recognized_chinese", "")),
            "pronunciation": {
                "score": int(pronunciation["score"]),
                "passed": bool(pronunciation["passed"]),
                "feedback": str(pronunciation["feedback"]),
            },
            "meaning": {
                "score": int(meaning["score"]),
                "passed": bool(meaning["passed"]),
                "feedback": str(meaning["feedback"]),
            },
            "overall_feedback": str(result.get("overall_feedback", "")),
        }
    except (KeyError, TypeError) as exc:
        raise JudgeError(f"大模型返回结构不符合约定：{exc}") from exc
