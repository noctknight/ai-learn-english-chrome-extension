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


# ---------- 本地 whisper（faster-whisper）：首选，词级时间戳、不消耗额度 ----------

_whisper_cache: dict[str, object] = {}


def whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return True


def _load_whisper():
    model_name = settings.whisper_model
    if model_name in _whisper_cache:
        return _whisper_cache[model_name]
    from faster_whisper import WhisperModel

    device = settings.whisper_device or "auto"
    try:
        model = WhisperModel(model_name, device=device, compute_type=settings.whisper_compute_type)
    except Exception:
        # MPS / CUDA 不可用时退回 CPU，别让对齐整条链路挂掉
        model = WhisperModel(model_name, device="cpu", compute_type=settings.whisper_compute_type)
    _whisper_cache[model_name] = model
    return model


def _wav_to_float32(wav_bytes: bytes):
    """自己用 ffmpeg 解成 16kHz float32，绕开 faster-whisper 里 PyAV 的版本坑。"""
    import numpy as np

    raw = _ffmpeg_wav(wav_bytes, extra=[], fmt="f32le")
    return np.frombuffer(raw, dtype="float32").copy()


def transcribe_whisper(wav_bytes: bytes) -> ASRResult:
    """本地 whisper 转写：直接拿词级时间戳。"""
    model = _load_whisper()
    segments, info = model.transcribe(
        _wav_to_float32(wav_bytes),
        language="en",
        word_timestamps=True,
        vad_filter=True,
        beam_size=settings.whisper_beam_size,
        condition_on_previous_text=False,
    )
    words: list[ASRWord] = []
    texts: list[str] = []
    for seg in segments:
        if seg.text:
            texts.append(seg.text.strip())
        for w in seg.words or []:
            text = (w.word or "").strip()
            if not text:
                continue
            words.append(
                ASRWord(text=text, start_ms=int(w.start * 1000), end_ms=int(w.end * 1000))
            )
    duration_ms = int(getattr(info, "duration", 0) * 1000)
    return ASRResult(words=words, duration_ms=duration_ms, raw_text=" ".join(texts))


# ---------- 方舟音频模型（分块）：没有火山录音识别权限时的替代 ----------

def ffmpeg_bin() -> str:
    """找 ffmpeg：配置优先 → PATH → 常见安装位置 → pip 装的 imageio-ffmpeg 自带二进制。

    launchd / 双击启动的进程拿不到 shell 的 PATH（不包含 /opt/homebrew/bin），
    所以 Homebrew 的 ffmpeg 要单独探一下，否则明明装了还会退到 imageio-ffmpeg。
    """
    import os
    import shutil

    if settings.ffmpeg_path:
        return settings.ffmpeg_path
    found = shutil.which("ffmpeg")
    if found:
        return found
    for cand in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - 环境相关
        raise ASRError("找不到 ffmpeg：装一个（brew install ffmpeg）或 pip install imageio-ffmpeg") from exc


def _ffmpeg_wav(audio_bytes: bytes, *, extra: list[str], out_path: str | None = None,
                fmt: str = "wav") -> bytes:
    """用 ffmpeg 转 16kHz 单声道音频；fmt 决定输出（wav / f32le），extra 放滤镜或 -ss/-t。"""
    import subprocess

    cmd = [ffmpeg_bin(), "-y", "-i", "pipe:0", "-ac", "1", "-ar", "16000"]
    cmd += extra
    if out_path:
        cmd += [out_path]
    else:
        cmd += ["-f", fmt, "pipe:1"]
    proc = subprocess.run(cmd, input=audio_bytes, capture_output=True)
    if proc.returncode != 0:
        raise ASRError("ffmpeg 转码失败：" + proc.stderr[-200:].decode(errors="replace"))
    return proc.stdout


def speech_segments(wav_bytes: bytes, *, max_seconds: float = 20.0,
                    min_seconds: float = 6.0,
                    duration_hint: float | None = None) -> list[tuple[float, float]]:
    """按静音切出说话区间，合并到 [min_seconds, max_seconds] 之间。

    纯函数化（只依赖 ffmpeg 的 silencedetect 输出），方便单测。
    """
    import re
    import subprocess

    proc = subprocess.run(
        [ffmpeg_bin(), "-i", "pipe:0", "-af", "silencedetect=noise=-35dB:d=0.30", "-f", "null", "-"],
        input=wav_bytes,
        capture_output=True,
    )
    stderr = proc.stderr.decode(errors="replace")
    duration_m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", stderr)
    total = 0.0
    if duration_m:
        h, m, s = duration_m.groups()
        total = int(h) * 3600 + int(m) * 60 + float(s)
    silences: list[tuple[float, float]] = []
    start = None
    for line in stderr.splitlines():
        m = re.search(r"silence_start: ([\d.]+)", line)
        if m:
            start = float(m.group(1))
            continue
        m = re.search(r"silence_end: ([\d.]+)", line)
        if m and start is not None:
            silences.append((start, float(m.group(1))))
            start = None
    if start is not None:
        silences.append((start, total or start + 1.0))

    # 静音之间就是说话段
    speech: list[tuple[float, float]] = []
    cursor = 0.0
    for s0, s1 in silences:
        if s0 - cursor > 0.2:
            speech.append((cursor, s0))
        cursor = s1
    if total and total - cursor > 0.2:
        speech.append((cursor, total))
    if not total:
        # 从管道读的时候 ffmpeg 报不出 Duration，只能按 16kHz 16bit 单声道的大小换算
        total = duration_hint or len(wav_bytes) / 32_000.0
    if not speech:
        speech = [(0.0, total or 30.0)]

    # 合并过短的段，切断过长的段
    merged: list[tuple[float, float]] = []
    for seg in speech:
        if merged and (seg[1] - merged[-1][0]) <= max_seconds and (seg[0] - merged[-1][1]) <= 1.0:
            merged[-1] = (merged[-1][0], seg[1])
        elif merged and (merged[-1][1] - merged[-1][0]) < min_seconds and (seg[1] - merged[-1][0]) <= max_seconds:
            merged[-1] = (merged[-1][0], seg[1])
        else:
            merged.append(seg)

    out: list[tuple[float, float]] = []
    for lo, hi in merged:
        while hi - lo > max_seconds:
            out.append((lo, lo + max_seconds))
            lo += max_seconds
        if hi - lo > 0.2:
            out.append((lo, hi))
    return out


_ARK_ASR_SYSTEM = (
    "你是语音转写器。给你一段影视剧的英文对白录音，逐词照抄你听到的英文，"
    "不要翻译、不要润色、不要补全、不要加标点以外的符号。"
    '严格输出 JSON：{"text":"听到的英文原文"}；听不清或没有对白就输出 {"text":""}。'
)


def transcribe_ark(audio_bytes: bytes) -> ASRResult:
    """方舟音频模型分块转写：块边界做时间戳，块内按词数摊时间。"""
    from .. import llm

    if not (settings.llm_api_key and settings.llm_base_url):
        raise ASRError("方舟音频模型未配置（VOCAB_LLM_API_KEY）")

    wav = _ffmpeg_wav(audio_bytes, extra=[])
    segments = speech_segments(
        wav,
        max_seconds=settings.ark_asr_chunk_seconds,
        duration_hint=len(wav) / 32_000.0,
    )
    segments = segments[: settings.ark_asr_max_chunks]

    words: list[ASRWord] = []
    texts: list[str] = []
    for lo, hi in segments:
        chunk = _ffmpeg_wav(
            wav,
            extra=["-ss", f"{lo:.2f}", "-t", f"{hi - lo:.2f}"],
        )
        try:
            data = llm.chat_json(
                _ARK_ASR_SYSTEM,
                [{"type": "input_audio", "input_audio": {
                    "data": base64.b64encode(chunk).decode("ascii"), "format": "wav"}}],
                model=settings.audio_model,
                thinking="disabled",
            )
        except llm.JudgeError:
            continue
        text = " ".join(str(data.get("text") or "").split())
        if not text:
            continue
        texts.append(text)
        toks = text.split()
        span = hi - lo
        step = span / max(1, len(toks))
        for k, tok in enumerate(toks):
            start = int((lo + k * step) * 1000)
            end = int((lo + (k + 1) * step) * 1000)
            words.append(ASRWord(tok, start, end))

    if not words:
        raise ASRError("方舟音频模型没有识别出对白（可能这段没有台词）")
    return ASRResult(words=words, duration_ms=int((segments[-1][1] if segments else 0) * 1000),
                     raw_text=" ".join(texts))


# ---------- 引擎选择 ----------

def resolve_engine(engine: str | None = None) -> str:
    name = (engine or settings.asr_engine or "auto").lower()
    if name != "auto":
        return name
    if whisper_available():
        return "whisper"
    if settings.llm_api_key and settings.llm_base_url:
        return "ark"
    if settings.speech_api_key or (settings.speech_app_id and settings.speech_access_key):
        return "volc"
    raise ASRError(
        "没有可用的语音识别引擎：装 faster-whisper（推荐）、配方舟 API Key，"
        "或开通火山录音文件识别后配 VOCAB_SPEECH_API_KEY"
    )


def transcribe_auto(audio_bytes: bytes, engine: str | None = None) -> tuple[ASRResult, str]:
    """按配置挑引擎转写，返回 (结果, 实际用的引擎名)。"""
    chosen = resolve_engine(engine)
    if chosen == "whisper":
        return transcribe_whisper(audio_bytes), "whisper"
    if chosen == "ark":
        return transcribe_ark(audio_bytes), "ark"
    if chosen == "volc":
        return transcribe(audio_bytes), "volc"
    raise ASRError(f"未知的语音识别引擎：{chosen}")
