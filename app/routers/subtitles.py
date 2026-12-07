"""字幕音频对齐：插件上传当前标签页的录音，ASR + 对齐后重写 SRT 与计划时间戳。

校准结果按「视频地址 + 模型」存在本地库（`alignment_records`）：同一集第二次进来
直接套用上次的映射，不再录音、不再跑 ASR。要重算就显式 `force=1`，或者先 reset。
"""
import json
import subprocess
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import LearningPlan
from ..subtitles import align_store, asr, alignment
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


def _get_plan(db: Session, plan_id: int) -> LearningPlan:
    plan = db.get(LearningPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail=f"计划 {plan_id} 不存在")
    if not plan.subtitle_path:
        raise HTTPException(status_code=400, detail="该计划还没有字幕，无法对齐")
    return plan


def _append_trace(plan: LearningPlan, observation: str) -> None:
    trace = json.loads(plan.trace_json or "[]")
    trace.append({"step": "align", "action": "asr_align", "observation": observation})
    plan.trace_json = json.dumps(trace, ensure_ascii=False)


@router.get("/alignment")
def get_alignment(
    plan_id: int,
    video_url: str = "",
    model: str = "",
    db: Session = Depends(get_db),
) -> dict:
    """查这一集有没有量过的偏移。命中时插件直接套用，不录音。"""
    plan = _get_plan(db, plan_id)
    model = model or align_store.model_label()
    key = align_store.video_key(video_url, plan.id)
    rec = align_store.find_record(db, key, model)
    if rec is None:
        return {"found": False, "video_key": key, "model": model, "plan_id": plan.id}
    payload = align_store.record_payload(rec)
    payload.update({"found": True, "plan_id": plan.id})
    return payload


@router.get("/alignments")
def list_alignments(plan_id: int | None = None, limit: int = 20, db: Session = Depends(get_db)) -> dict:
    """所有校准记录（新→旧），用来核对「哪一集用哪个模型量出了多少偏移」。"""
    records = align_store.list_records(db, plan_id=plan_id, limit=max(1, min(limit, 200)))
    return {"count": len(records), "records": [align_store.record_payload(r) for r in records]}


@router.post("/alignment/apply")
def apply_alignment(
    plan_id: int = Form(...),
    video_url: str = Form(""),
    model: str = Form(""),
    db: Session = Depends(get_db),
) -> dict:
    """只套用已有记录（不需要音频）。插件启动会话时用这个，避免为了几次调用传录音。"""
    plan = _get_plan(db, plan_id)
    model = model or align_store.model_label()
    key = align_store.video_key(video_url, plan.id)
    rec = align_store.find_record(db, key, model)
    if rec is None:
        raise HTTPException(status_code=404, detail="这一集还没有校准记录")
    try:
        payload = align_store.apply_record(db, rec, plan)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=410, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _append_trace(plan, f"复用校准记录 #{rec.id}（{rec.model}，残差 {rec.median_residual_ms}ms）")
    db.commit()
    return payload


@router.post("/alignment/reset")
def reset_alignment(
    plan_id: int = Form(...),
    video_url: str = Form(""),
    model: str = Form(""),
    all_models: bool = Form(False),
    db: Session = Depends(get_db),
) -> dict:
    """丢掉校准记录并把时间轴恢复成原始字幕，下次进来会重新录一遍。"""
    plan = _get_plan(db, plan_id)
    if all_models:
        # 记录可能属于同一部片的另一个计划，按 video_key 全局找，别再按 plan_id 过滤
        key = align_store.video_key(video_url, plan.id)
        recs = [r for r in align_store.list_records(db, limit=500) if r.video_key == key]
    else:
        model = model or align_store.model_label()
        rec = align_store.find_record(db, align_store.video_key(video_url, plan.id), model)
        recs = [rec] if rec else []
    if not recs:
        raise HTTPException(status_code=404, detail="没有可清除的校准记录")
    for rec in recs:
        align_store.revert_record(db, rec, plan)
    return {"removed": len(recs), "subtitle_path": plan.subtitle_path}


@router.post("/align")
async def align_subtitle(
    plan_id: int = Form(..., description="要校准的学习计划 id"),
    audio: UploadFile | None = File(None, description="当前标签页的录音（webm/opus/wav/mp3，≤100MB）"),
    video_url: str = Form("", description="播放页地址，作为校准记录的键（会去掉 query）"),
    force: bool = Form(False, description="true = 忽略已有记录重新识别"),
    db: Session = Depends(get_db),
) -> dict:
    plan = _get_plan(db, plan_id)
    model = align_store.model_label()
    key = align_store.video_key(video_url, plan.id)
    base = align_store.base_srt_path(plan.subtitle_path)

    # 有记录且没要求重算：直接套用，完全不碰音频
    if not force:
        rec = align_store.find_record(db, key, model)
        if rec is not None:
            try:
                payload = align_store.apply_record(db, rec, plan)
            except (FileNotFoundError, ValueError) as exc:
                raise HTTPException(status_code=410, detail=f"校准记录失效：{exc}") from exc
            _append_trace(plan, f"复用校准记录 #{rec.id}（{rec.model}，残差 {rec.median_residual_ms}ms）")
            db.commit()
            return payload

    if audio is None:
        raise HTTPException(
            status_code=400,
            detail="这一集还没有校准记录，需要上传录音（或者先 POST /subtitles/alignment/apply 套用别的记录）",
        )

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

    model = align_store.model_label(engine)
    if not base.exists():
        raise HTTPException(status_code=410, detail=f"找不到原始字幕 {base}")
    cues = parse_srt(base)
    report = alignment.align(cues, asr_result.words, min_anchors=settings.align_min_anchors)
    if not report.applied:
        raise HTTPException(status_code=422, detail=report.reason)

    aligned_path = base.with_name(base.stem + "_aligned" + base.suffix)
    write_srt(report.aligned_cues, aligned_path)

    # plan_items 的时间戳是运行时真正用的，必须和 SRT 一起按同一映射重写
    original_items = [{"id": it.id, "start_ms": it.start_ms, "end_ms": it.end_ms} for it in plan.items]
    for item in plan.items:
        new_start = report.map_time(item.start_ms)
        new_end = report.map_time(item.end_ms)
        item.start_ms = max(0, new_start)
        item.end_ms = max(item.start_ms + 100, new_end)

    plan.subtitle_path = str(aligned_path)
    rec = align_store.save_record(
        db,
        plan=plan,
        url=video_url,
        engine=engine,
        model=model,
        base_srt=base,
        aligned_srt=aligned_path,
        pieces=report.pieces,
        original_items=original_items,
        confidence=report.confidence,
        median_residual_ms=report.median_residual_ms,
        matched_tokens=report.matched_tokens,
        segments=report.segments,
    )
    _append_trace(
        plan,
        (
            f"按标签页录音对齐（{model}）：锚点 {report.matched_tokens} 个、"
            f"{report.segments} 段映射、残差中位 {round(report.median_residual_ms)}ms、"
            f"置信度 {report.confidence:.2f}"
        ),
    )
    db.commit()

    return {
        "plan_id": plan.id,
        "subtitle_path": str(aligned_path),
        "confidence": round(report.confidence, 3),
        "segments": report.segments,
        "matched_tokens": report.matched_tokens,
        "median_residual_ms": round(report.median_residual_ms),
        "engine": engine,
        "model": model,
        "record_id": rec.id,
        "video_key": key,
        "cached": False,
        "offset_ms": align_store.record_payload(rec)["offset_ms"],
        "slope": align_store.record_payload(rec)["slope"],
        # 把分段映射也回给插件（排查用），items 是真正生效的绝对时间
        "pieces": align_store.pieces_to_json(report.pieces),
        "items": align_store.items_payload(plan),
    }
