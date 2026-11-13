"""方舟大模型能力：台词分析、语音评估、中文释义 TTS。

通过火山引擎方舟（Ark）OpenAI 兼容接口调用豆包模型。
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


def _chat_json(content: str | list, system_prompt: str) -> dict:
    _require_config()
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
            resp = client.post(
                settings.llm_base_url.rstrip("/") + "/chat/completions", headers=headers, json=payload
            )
            resp.raise_for_status()
            return json.loads(resp.json()["choices"][0]["message"]["content"])
    except (httpx.HTTPError, KeyError, json.JSONDecodeError) as exc:
        raise JudgeError(f"大模型调用失败：{exc}") from exc


# ---------- API1：台词分析 ----------

_LINE_SYSTEM = (
    "你是英语教研专家，面向 5-10 岁儿童及成人学习者。给定一句英文电影台词，"
    "挑出最有学习价值的词汇和短句（优先高频词、核心搭配、可复用句型，跳过过于简单或生僻罕用的词）。"
    "严格输出 JSON：{\"words\":[{\"word\":\"\",\"pos\":\"\",\"meaning\":\"中文释义\",\"difficulty\":1-3,"
    "\"reason\":\"为什么值得学\"}],\"sentences\":[{\"text\":\"\",\"note\":\"句型/搭配说明\"}]}。"
    "台词为空或无法分析时返回 {\"words\":[],\"sentences\":[]}。"
)


def analyze_line(line: str) -> dict:
    result = _chat_json(line or "", _LINE_SYSTEM)
    return {
        "words": result.get("words", []),
        "sentences": result.get("sentences", []),
    }


# ---------- API2：单条语音双判断 ----------

_SPEECH_SYSTEM = (
    "你是一名面向英语学习者（含 5-10 岁儿童）的老师。用户的一条录音里包含两部分："
    "先朗读/跟读英文，随后口头说自己想到的中文翻译，顺序可能不固定，也可能只说一部分。"
    "严格输出 JSON：recognized_english、recognized_chinese、"
    "pronunciation(对象：score 0-100、passed、feedback)、"
    "meaning(对象：score 0-100、passed、feedback)、"
    "correct_meaning(该英文正确、简洁的中文释义)、"
    "overall_feedback(先鼓励再指出问题，儿童能听懂)。缺少某部分时对应项判不通过并说明。"
)


def evaluate_speech(target_text: str, audio_bytes: bytes, audio_format: str) -> dict:
    audio_b64 = base64.b64encode(audio_bytes).decode("ascii")
    content = [
        {"type": "text", "text": f"目标英文：{target_text}\n请按约定 JSON 结构评估录音中的英文跟读与中文翻译。"},
        {"type": "input_audio", "input_audio": {"data": audio_b64, "format": audio_format}},
    ]
    result = _chat_json(content, _SPEECH_SYSTEM)
    try:
        p, m = result["pronunciation"], result["meaning"]
        return {
            "recognized_english": str(result.get("recognized_english", "")),
            "recognized_chinese": str(result.get("recognized_chinese", "")),
            "pronunciation": {
                "score": int(p["score"]), "passed": bool(p["passed"]), "feedback": str(p["feedback"]),
            },
            "meaning": {
                "score": int(m["score"]), "passed": bool(m["passed"]), "feedback": str(m["feedback"]),
            },
            "correct_meaning": str(result.get("correct_meaning", "")),
            "overall_feedback": str(result.get("overall_feedback", "")),
        }
    except (KeyError, TypeError) as exc:
        raise JudgeError(f"大模型返回结构不符合约定：{exc}") from exc


# ---------- API2 附属：中文释义 TTS ----------

def synthesize_speech(text: str) -> bytes:
    """把中文释义合成为语音，返回音频二进制。"""
    _require_config()
    headers = {"Authorization": f"Bearer {settings.llm_api_key}", "Content-Type": "application/json"}
    payload = {
        "model": settings.tts_model,
        "input": text,
        "voice": settings.tts_voice,
        "response_format": settings.tts_format,
    }
    try:
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            resp = client.post(
                settings.llm_base_url.rstrip("/") + "/audio/speech", headers=headers, json=payload
            )
            resp.raise_for_status()
            return resp.content
    except httpx.HTTPError as exc:
        raise JudgeError(f"语音合成失败：{exc}") from exc
