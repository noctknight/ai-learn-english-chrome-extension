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
    thinking: str | None = None,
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
    # seed 系列是推理模型：默认会先输出一大段思考，实测把 3 秒的活拖到 70 秒
    if thinking:
        payload["thinking"] = {"type": thinking}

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


def chat_json(
    system_prompt: str,
    user_content: str | list[dict],
    *,
    model: str | None = None,
    thinking: str | None = None,
) -> dict:
    message = chat_messages(
        [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_content}],
        model=model,
        json_mode=True,
        thinking=thinking,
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


_TRANSLATE_SYSTEM = (
    "你是字幕翻译。给你一批英文台词（来自影视剧字幕，可能是口语、俚语或断句不完整的半句），"
    "逐条翻成自然、口语化的简体中文，面向中文母语的学习者。"
    "严格输出 JSON：{\"items\":[{\"i\":序号,\"zh\":\"中文翻译\"}]}，序号必须与输入一致。"
    "不要解释、不要加注音、不要合并或省略条目；某条实在不完整就按字面翻。"
)


def translate_lines(lines: list[str], batch: int = 40) -> dict[str, str]:
    """成批翻译英文字幕，给「只有英文字幕」的片子补中文。

    返回 {英文原文: 中文}；失败的批次跳过（计划里那句就留空，下次生成还能再补）。
    """
    out: dict[str, str] = {}
    todo = [ln.strip() for ln in lines if ln and ln.strip()]
    for start in range(0, len(todo), batch):
        chunk = todo[start: start + batch]
        numbered = "\n".join(f"{i + 1}. {ln}" for i, ln in enumerate(chunk))
        try:
            data = chat_json(_TRANSLATE_SYSTEM, numbered, model=settings.chat_model)
        except JudgeError:
            continue
        for row in data.get("items") or []:
            try:
                idx = int(row.get("i"))
            except (TypeError, ValueError):
                continue
            zh = (row.get("zh") or "").strip()
            if 1 <= idx <= len(chunk) and zh:
                out[chunk[idx - 1]] = zh
    return out


def analyze_line(line: str) -> dict:
    result = chat_json(_LINE_SYSTEM, line or "", model=settings.chat_model)
    return {"words": result.get("words", []), "sentences": result.get("sentences", [])}


# ---------- 音频理解（音频模型） ----------

_SPEECH_SYSTEM = """你是英语口语考官，评估一条「整句跟读」录音。学员只念英文，不要求念中文意思。

严格输出 JSON：
{
 "complete": true/false,
 "heard_english": "你听到的英文",
 "heard_chinese": "",
 "score": 0-100,
 "grade": "retry|pass|good|perfect",
 "accuracy": 0-100,
 "fluency": 0-100,
 "pronunciation": 0-100,
 "prosody": 0-100,
 "corrections": [{"type": "missing_word|wrong_word|pronunciation|grammar", "detail": "具体问题，≤30字", "tip": "怎么改，≤20字"}],
 "overall_feedback": "先鼓励再指出问题，儿童能听懂的一句中文，≤40字"
}

输出要短：corrections 最多 2 条，heard_english 只写关键内容，不要复述全文。

complete 判定：是否把目标英文完整念完。漏 2 个以上实词、只念前半句、明显跳读 → false；口音重但词都念全 → true。
complete=false 时 score 给 0、grade=retry，corrections 写清楚漏了什么。

打分校准（必须严格遵守，不要凭感觉）：
- 内容正确、没有明显错误（词都念对、句子完整）→ 60 分，grade=pass。这是及格线，只要没错就给到 60。
- 在 60 基础上，流畅（少停顿、不逐词蹦）且发音标准（无明显错音）→ 90 分，grade=good。
- 在 90 基础上，重音、语调、语速、口音都接近母语 → 100 分，grade=perfect。
- 出现漏词、错词、语法错误 → 60 分以下，grade=retry，每个错误单独写进 corrections。
- 不要因为「没说中文意思」扣分，heard_chinese 留空即可。
- accuracy/fluency/pronunciation/prosody 四个分项各自 0-100，总分与它们整体表现一致，不要出现分项都很高但总分 40 的矛盾。
只输出 JSON。"""

_WORD_SYSTEM = """你是英语发音老师，评估一条「单个单词跟读」录音。

严格输出 JSON：
{
 "complete": true/false,
 "heard_english": "你听到的内容",
 "score": 0-100,
 "grade": "retry|pass|good|perfect",
 "accuracy": 0-100,
 "fluency": 0-100,
 "pronunciation": 0-100,
 "prosody": 0-100,
 "corrections": [{"type": "wrong_word|pronunciation|missing_word", "detail": "≤24字", "tip": "≤16字"}],
 "overall_feedback": "一句中文鼓励，≤24字"
}

判定：
- 完全没念这个单词、念成别的词 → complete=false，score=0，grade=retry。
- 念对了但发音不标准 → complete=true，score=60 左右。
- 发音清楚准确 → 90；接近母语（重音、元音饱满）→ 100。
只输出 JSON。"""


def _normalize_speech_result(result: dict) -> dict:
    def _int(key: str, default: int = 0) -> int:
        try:
            return max(0, min(100, int(result.get(key, default))))
        except (TypeError, ValueError):
            return default

    complete = bool(result.get("complete", True))
    score = 0 if not complete else _int("score")
    grade = str(result.get("grade") or ("retry" if not complete else "pass"))
    if grade not in {"retry", "pass", "good", "perfect"}:
        grade = "pass" if complete else "retry"

    corrections = result.get("corrections")
    if not isinstance(corrections, list):
        corrections = []

    return {
        "complete": complete,
        "recognized_english": str(result.get("heard_english", "")),
        "recognized_chinese": str(result.get("heard_chinese", "")),
        "score": score,
        "grade": grade,
        "accuracy": _int("accuracy"),
        "fluency": _int("fluency"),
        "pronunciation": _int("pronunciation"),
        "prosody": _int("prosody"),
        "corrections": [
            {
                "type": str(c.get("type", "")),
                "detail": str(c.get("detail", "")),
                "tip": str(c.get("tip", "")),
            }
            for c in corrections if isinstance(c, dict)
        ],
        "overall_feedback": str(result.get("overall_feedback", "")),
    }


def evaluate_word_speech(target_word: str, audio_bytes: bytes, audio_format: str) -> dict:
    """单词级跟读：只判断这个词念没念对，用于「先学单词再学整句」。"""
    audio_b64 = base64.b64encode(audio_bytes).decode("ascii")
    result = chat_json(
        _WORD_SYSTEM,
        [
            {"type": "text", "text": f"目标单词：{target_word}\n请按约定 JSON 评估录音。"},
            {"type": "input_audio", "input_audio": {"data": audio_b64, "format": audio_format}},
        ],
        model=settings.audio_model,
        thinking="disabled",
    )
    out = _normalize_speech_result(result)
    return {
        "word": target_word,
        "complete": out["complete"],
        "recognized_english": out["recognized_english"],
        "score": out["score"],
        "grade": out["grade"],
        "accuracy": out["accuracy"],
        "fluency": out["fluency"],
        "pronunciation": out["pronunciation"],
        "prosody": out["prosody"],
        "corrections": out["corrections"],
        "overall_feedback": out["overall_feedback"],
    }


def evaluate_speech(target_text: str, audio_bytes: bytes, audio_format: str) -> dict:
    audio_b64 = base64.b64encode(audio_bytes).decode("ascii")
    result = chat_json(
        _SPEECH_SYSTEM,
        [
            {"type": "text", "text": f"目标英文：{target_text}\n请按约定 JSON 评估录音。"},
            {"type": "input_audio", "input_audio": {"data": audio_b64, "format": audio_format}},
        ],
        model=settings.audio_model,
        thinking="disabled",   # 打分不需要长思考，关掉后从 ~70s 降到 ~3s
    )

    return _normalize_speech_result(result)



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
