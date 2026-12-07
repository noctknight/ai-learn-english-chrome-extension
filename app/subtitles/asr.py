"""火山录音文件极速识别（flash）：一次请求返回词级时间戳，用于字幕音频对齐。

接口文档：https://www.volcengine.com/docs/6561/1631584
- `POST /api/v3/auc/bigmodel/recognize/flash`，一次请求即返回，无需轮询
- 新版控制台只发 `X-Api-Key`；旧版控制台发 app id + access key 两个头
- 响应里 `result.utterances[].words[]` 带每个词的 start/end（毫秒）
"""
import base64
import uuid
from dataclasses import dataclass

import httpx

from ..config import settings


class ASRError(RuntimeError):
    """语音识别未配置或调用失败。"""


@dataclass
class ASRWord:
    text: str
    start_ms: int
    end_ms: int


@dataclass
class ASRResult:
    words: list[ASRWord]
    duration_ms: int
    raw_text: str


def _headers() -> dict[str, str]:
    request_id = str(uuid.uuid4())
    if settings.speech_api_key:
        return {
            "X-Api-Key": settings.speech_api_key,
            "X-Api-Resource-Id": settings.speech_resource_id,
            "X-Api-Request-Id": request_id,
            "X-Api-Sequence": "-1",
        }
    if settings.speech_app_id and settings.speech_access_key:
        return {
            "X-Api-App-Key": settings.speech_app_id,
            "X-Api-Access-Key": settings.speech_access_key,
            "X-Api-Resource-Id": settings.speech_resource_id,
            "X-Api-Request-Id": request_id,
            "X-Api-Sequence": "-1",
        }
    raise ASRError(
        "语音识别未配置：请在 .env 设置 VOCAB_SPEECH_API_KEY（新版控制台 App Key），"
        "或同时设置 VOCAB_SPEECH_APP_ID / VOCAB_SPEECH_ACCESS_KEY（旧版控制台）"
    )


def parse_response(payload: dict) -> ASRResult:
    """把 flash 接口的 JSON 解析成词级结果（单独成函数，方便单测）。"""
    result = payload.get("result") or {}
    words: list[ASRWord] = []
    for utt in result.get("utterances") or []:
        for w in utt.get("words") or []:
            text = (w.get("text") or "").strip()
            if not text:
                continue
            words.append(
                ASRWord(
                    text=text,
                    start_ms=int(w.get("start_time", 0)),
                    end_ms=int(w.get("end_time", 0)),
                )
            )
    duration_ms = int((payload.get("audio_info") or {}).get("duration", 0) or 0)
    return ASRResult(words=words, duration_ms=duration_ms, raw_text=result.get("text", "") or "")


def transcribe(audio_bytes: bytes) -> ASRResult:
    """上传一段音频（wav/mp3/ogg opus，≤2h、≤100MB），返回词级时间戳。"""
    if not audio_bytes:
        raise ASRError("音频为空")
    headers = _headers()
    uid = settings.speech_api_key or settings.speech_app_id
    body = {
        "user": {"uid": uid or "ai-learn-english"},
        "audio": {"data": base64.b64encode(audio_bytes).decode("ascii")},
        "request": {"model_name": "bigmodel"},
    }
    url = settings.speech_base_url.rstrip("/") + "/api/v3/auc/bigmodel/recognize/flash"

    try:
        with httpx.Client(timeout=settings.speech_timeout_seconds) as client:
            resp = client.post(url, headers=headers, json=body)
    except httpx.HTTPError as exc:
        raise ASRError(f"语音识别请求失败：{exc}") from exc

    status = resp.headers.get("X-Api-Status-Code", "")
    if status != "20000000":
        message = resp.headers.get("X-Api-Message", resp.text[:200])
        logid = resp.headers.get("X-Tt-Logid", "")
        raise ASRError(f"语音识别失败（code={status or 'unknown'}，message={message}，logid={logid}）")

    try:
        return parse_response(resp.json())
    except (ValueError, TypeError) as exc:
        raise ASRError(f"语音识别响应解析失败：{exc}") from exc
