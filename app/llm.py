"""方舟大模型能力：文本对话/工具调用、音频理解、中文释义 TTS。

- 文本模型（deepseek-v4-1-flash）：台词分析、学习计划 ReAct 推理、主对话
- 音频模型（doubao-seed-2-1-lite）：跟读录音转写与发音/翻译判断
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


def chat_messages(
    messages: list[dict],
    *,
    model: str | None = None,
    tools: list[dict] | None = None,
    json_mode: bool = False,
    temperature: float = 0.1,
) -> dict:
    """调用 Chat Completions，返回 assistant message（可能含 tool_calls）。"""
    _require_config()
    payload: dict = {
        "model": model or settings.chat_model,
        "messages": messages,
        "temperature": temperature,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    try:
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            resp = client.post(
                settings.llm_base_url.rstrip("/") + "/chat/completions",
                headers={
                    "Authorization": f"Bearer {settings.llm_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]
    except (httpx.HTTPError, KeyError, json.JSONDecodeError) as exc:
        raise JudgeError(f"大模型调用失败：{exc}") from exc


def chat_json(system_prompt: str, user_content: str | list[dict], *, model: str | None = None) -> dict:
    message = chat_messages(
        [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_content}],
        model=model,
        json_mode=True,
    )
    raw = message.get("content") or "{}"
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise JudgeError(f"大模型返回非 JSON：{raw[:200]}") from exc


# ---------- 台词分析（文本模型） ----------

_LINE_SYSTEM = (
    "你是英语教研专家，面向 5-10 岁儿童及成人学习者。给定一句英文电影台词，"
    "挑出最有学习价值的词汇和短句（优先高频词、核心搭配、可复用句型，跳过过于简单或生僻罕用的词）。"
    "严格输出 JSON：{\"words\":[{\"word\":\"\",\"pos\":\"\",\"meaning\":\"中文释义\",\"difficulty\":1-3,"
    "\"reason\":\"为什么值得学\"}],\"sentences\":[{\"text\":\"\",\"note\":\"句型/搭配说明\"}]}。"
    "台词为空或无法分析时返回 {\"words\":[],\"sentences\":[]}。"
)


def analyze_line(line: str) -> dict:
    result = chat_json(_LINE_SYSTEM, line or "", model=settings.chat_model)
    return {"words": result.get("words", []), "sentences": result.get("sentences", [])}


# ---------- 音频理解（音频模型） ----------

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
    result = chat_json(
        _SPEECH_SYSTEM,
        [
            {"type": "text", "text": f"目标英文：{target_text}\n请按约定 JSON 结构评估录音中的英文跟读与中文翻译。"},
            {"type": "input_audio", "input_audio": {"data": audio_b64, "format": audio_format}},
        ],
        model=settings.audio_model,
    )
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


# ---------- 中文释义 TTS ----------

def synthesize_speech(text: str) -> bytes:
    _require_config()
    payload = {
        "model": settings.tts_model,
        "input": text,
        "voice": settings.tts_voice,
        "response_format": settings.tts_format,
    }
    try:
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            resp = client.post(
                settings.llm_base_url.rstrip("/") + "/audio/speech",
                headers={
                    "Authorization": f"Bearer {settings.llm_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            resp.raise_for_status()
            return resp.content
    except httpx.HTTPError as exc:
        raise JudgeError(f"语音合成失败：{exc}") from exc
