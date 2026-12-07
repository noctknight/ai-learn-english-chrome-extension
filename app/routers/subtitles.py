"""字幕音频对齐：插件上传当前标签页的录音，ASR + 对齐后重写 SRT 与计划时间戳。"""
import json
import subprocess
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import LearningPlan
from ..subtitles import asr, alignment
from ..subtitles.service import parse_srt, write_srt

router = APIRouter(prefix="/subtitles", tags=["subtitles"])

MAX_AUDIO_BYTES = 100 * 1024 * 1024


def _to_wav(audio_bytes: bytes) -> bytes:
    """浏览器录的是 webm/opus，统一转 16kHz 单声道 wav 再喂给 ASR。"""
    proc = subprocess.run(
        [asr.ffmpeg_bin(), "-y", "-i", "pipe:0", "-ac", "1", "-ar", "16000", "-f", "wav", "pipe:1"],
        input=audio_bytes,
        capture_output=True,
    )
    if proc.returncode != 0 or not proc.stdout:
        detail = proc.stderr[-300:].decode(errors="replace")
        raise HTTPException(status_code=400, detail=f"音频转码失败：{detail}")
    return proc.stdout


@router.post("/align")
async def align_subtitle(
    plan_id: int = Form(..., description="要校准的学习计划 id"),
    audio: UploadFile = File(..., description="当前标签页的录音（webm/opus/wav/mp3，≤100MB）"),
    db: Session = Depends(get_db),
) -> dict:
    plan = db.get(LearningPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail=f"计划 {plan_id} 不存在")
    if not plan.subtitle_path:
        raise HTTPException(status_code=400, detail="该计划还没有字幕，无法对齐")

    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="录音为空")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="录音超过 100MB")

    wav_bytes = _to_wav(audio_bytes)
    try:
        asr_result, engine = asr.transcribe_auto(wav_bytes)
    except asr.ASRError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    src = Path(plan.subtitle_path)
    cues = parse_srt(src)
    report = alignment.align(cues, asr_result.words, min_anchors=settings.align_min_anchors)
    if not report.applied:
        raise HTTPException(status_code=422, detail=report.reason)

    aligned_path = src.with_name(src.stem + "_aligned" + src.suffix)
    write_srt(report.aligned_cues, aligned_path)

    # plan_items 的时间戳是运行时真正用的，必须和 SRT 一起按同一映射重写
    for item in plan.items:
        new_start = report.map_time(item.start_ms)
        new_end = report.map_time(item.end_ms)
        item.start_ms = max(0, new_start)
        item.end_ms = max(item.start_ms + 100, new_end)

    plan.subtitle_path = str(aligned_path)
    trace = json.loads(plan.trace_json or "[]")
    trace.append(
        {
            "step": "align",
            "action": "asr_align",
            "observation": (
                f"按标签页录音对齐（{engine}）：锚点 {report.matched_tokens} 个、"
                f"{report.segments} 段映射、残差中位 {round(report.median_residual_ms)}ms、"
                f"置信度 {report.confidence:.2f}"
            ),
        }
    )
    plan.trace_json = json.dumps(trace, ensure_ascii=False)
    db.commit()

    return {
        "plan_id": plan.id,
        "subtitle_path": str(aligned_path),
        "confidence": round(report.confidence, 3),
        "segments": report.segments,
        "matched_tokens": report.matched_tokens,
        "median_residual_ms": round(report.median_residual_ms),
        "engine": engine,
        # 把分段映射也回给插件：本地缓存的 items 要按同一映射即时改写，
        # 不能等下次进页面才生效
        "pieces": [
            {"lo": round(lo), "hi": round(hi), "slope": round(slope, 6), "intercept": round(intercept, 3)}
            for lo, hi, slope, intercept in report.pieces
        ],
    }
