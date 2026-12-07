"""校准记录的存取与复用。

一条记录 = 某个「视频地址 + 识别模型」上量过的一次字幕偏移。
下次再打开同一集，直接把 `pieces` 里的仿射参数套到字幕和 plan_items 上，
不再录音、不再跑 ASR（whisper 在 CPU 上 100 秒音频要 50 秒，没必要每次重算）。

重算永远从「对齐前的原始字幕」出发：`plan.subtitle_path` 指向 `*_aligned.srt` 时
先剥回 base，避免第二次对齐把偏移叠加两遍。
"""
import json
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import AlignmentRecord, LearningPlan
from .asr import resolve_engine
from .service import parse_srt, write_srt

_ALIGNED_SUFFIX = "_aligned"


def normalize_video_url(url: str | None) -> str:
    """去掉 query / hash，只留 scheme://host/path，作为「同一集」的判断依据。

    爱奇艺播放页常带 `?vfrm=2-3-0-1&t=...` 之类跟踪参数，同一集每次都不一样，
    留着会让缓存永远命中不了。
    """
    raw = (url or "").strip()
    if not raw:
        return ""
    from urllib.parse import urlsplit

    parts = urlsplit(raw)
    if not parts.scheme or not parts.netloc:
        return raw.split("#")[0].split("?")[0].rstrip("/")
    path = parts.path.rstrip("/") or "/"
    return f"{parts.scheme}://{parts.netloc.lower()}{path}"


def video_key(url: str | None, plan_id: int | None) -> str:
    key = normalize_video_url(url)
    if key:
        return key
    # 没传地址（例如 curl 手工调用）时退化成按计划缓存
    return f"plan:{plan_id}" if plan_id else ""


def model_label(engine: str | None = None) -> str:
    """记录实际用的模型文件，换模型（tiny.en → base.en）会自然失效、重新校准。"""
    eng = engine or resolve_engine(settings.asr_engine)
    if eng == "whisper":
        return f"whisper:{settings.whisper_model}"
    if eng == "ark":
        return f"ark:{settings.audio_model}"
    if eng == "volc":
        return f"volc:{settings.speech_resource_id}"
    return eng


def base_srt_path(path: str | Path) -> Path:
    """`xxx_aligned.srt` → `xxx.srt`；本来就是原始字幕则原样返回。"""
    p = Path(path)
    if p.stem.endswith(_ALIGNED_SUFFIX):
        return p.with_name(p.stem[: -len(_ALIGNED_SUFFIX)] + p.suffix)
    return p


def map_time(pieces: list, ms: float) -> int:
    if not pieces:
        return round(ms)
    seg = next((p for p in pieces if p[0] <= ms <= p[1]), None)
    if seg is None:
        seg = pieces[0] if ms < pieces[0][0] else pieces[-1]
    return max(0, round(seg[2] * ms + seg[3]))


def pieces_to_json(pieces: list) -> list[dict]:
    return [
        {"lo": round(lo), "hi": round(hi), "slope": round(slope, 6), "intercept": round(intercept, 3)}
        for lo, hi, slope, intercept in pieces
    ]


def pieces_from_json(raw: str | list | None) -> list[tuple[float, float, float, float]]:
    try:
        items = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except ValueError:
        return []
    out = []
    for p in items:
        try:
            out.append((float(p["lo"]), float(p["hi"]), float(p["slope"]), float(p["intercept"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def find_record(db: Session, key: str, model: str) -> AlignmentRecord | None:
    if not key:
        return None
    return db.scalar(
        select(AlignmentRecord).where(
            AlignmentRecord.video_key == key, AlignmentRecord.model == model
        )
    )


def list_records(db: Session, plan_id: int | None = None, limit: int = 20) -> list[AlignmentRecord]:
    stmt = select(AlignmentRecord).order_by(AlignmentRecord.updated_at.desc()).limit(limit)
    if plan_id:
        stmt = stmt.where(AlignmentRecord.plan_id == plan_id)
    return list(db.scalars(stmt))


def _shift_at_mid(pieces: list) -> int:
    lo, hi, slope, intercept = pieces[0]
    mid = (lo + hi) / 2.0
    return round((slope - 1.0) * mid + intercept)


def record_payload(rec: AlignmentRecord) -> dict:
    """给插件 / 命令行看的一条记录。offset 单独抽出来，方便一眼看偏移是多少。"""
    pieces = pieces_from_json(rec.pieces_json)
    return {
        "id": rec.id,
        "plan_id": rec.plan_id,
        "video_url": rec.video_url,
        "video_key": rec.video_key,
        "engine": rec.engine,
        "model": rec.model,
        "confidence": round(rec.confidence, 3),
        "segments": rec.segments,
        "median_residual_ms": rec.median_residual_ms,
        "matched_tokens": rec.matched_tokens,
        "applied_count": rec.applied_count,
        # 测量区间中点处字幕需要平移多少：正数 = 字幕要往后推。
        # 不能直接用 intercept（那是 t=0 处的值），fps 不一致时它会把整体平移量说偏。
        "offset_ms": _shift_at_mid(pieces) if len(pieces) == 1 else None,
        "slope": round(pieces[0][2], 4) if len(pieces) == 1 else None,
        "pieces": pieces_to_json(pieces),
        "updated_at": rec.updated_at.isoformat(timespec="seconds") if rec.updated_at else "",
        "created_at": rec.created_at.isoformat(timespec="seconds") if rec.created_at else "",
    }


def save_record(
    db: Session,
    *,
    plan: LearningPlan,
    url: str,
    engine: str,
    model: str,
    base_srt: Path,
    aligned_srt: Path,
    pieces: list,
    original_items: list[dict],
    confidence: float,
    median_residual_ms: float,
    matched_tokens: int,
    segments: int,
) -> AlignmentRecord:
    key = video_key(url, plan.id)
    rec = find_record(db, key, model)
    if rec is None:
        rec = AlignmentRecord(video_key=key, model=model)
        db.add(rec)
        rec.applied_count = 0
    rec.plan_id = plan.id
    rec.video_url = url or rec.video_url
    rec.engine = engine
    rec.base_srt = str(base_srt)
    rec.aligned_srt = str(aligned_srt)
    rec.pieces_json = json.dumps(pieces_to_json(pieces), ensure_ascii=False)
    rec.original_items_json = merge_baseline(rec.original_items_json, plan.id, original_items)
    rec.confidence = confidence
    rec.median_residual_ms = int(round(median_residual_ms))
    rec.matched_tokens = matched_tokens
    rec.segments = segments
    now = datetime.now()
    rec.updated_at = now
    if not rec.created_at:
        rec.created_at = now
    return rec


def apply_record(db: Session, rec: AlignmentRecord, plan: LearningPlan) -> dict:
    """把记录里的映射套回计划：重写 SRT + plan_items，不跑 ASR。

    返回给插件的 payload（含 pieces，插件据此改本地缓存的 items）。
    """
    pieces = pieces_from_json(rec.pieces_json)
    if not pieces:
        raise ValueError("校准记录里没有映射参数")

    src = base_srt_path(rec.base_srt or plan.subtitle_path)
    if not src.exists():
        raise FileNotFoundError(f"找不到原始字幕 {src}")
    cues = parse_srt(src)
    aligned = []
    for cue in cues:
        start = map_time(pieces, cue["start_ms"])
        end = max(start + 100, map_time(pieces, cue["end_ms"]))
        aligned.append({**cue, "start_ms": start, "end_ms": end})
    out_path = src.with_name(src.stem + _ALIGNED_SUFFIX + src.suffix)
    write_srt(aligned, out_path)

    # 时间轴映射必须基于「原始时间」。三种来源，优先级从高到低：
    # 1. 记录里存过这个计划的基线（精确）；
    # 2. 计划的字幕已经指向 *_aligned.srt → 当前 items 是对齐后的，用逆变换反推；
    # 3. 其余情况当前 items 就是原始时间（新计划 / 换了片源重新生成），直接用。
    before = baseline_for(rec, plan.id)
    was_aligned = Path(plan.subtitle_path or "").stem.endswith(_ALIGNED_SUFFIX)
    fresh_baseline: list[dict] = []
    for item in plan.items:
        old = before.get(item.id)
        if old:
            start_ms, end_ms = old["start_ms"], old["end_ms"]
        elif was_aligned:
            start_ms, end_ms = unmap_time(pieces, item.start_ms), unmap_time(pieces, item.end_ms)
        else:
            start_ms, end_ms = item.start_ms, item.end_ms
        fresh_baseline.append({"id": item.id, "start_ms": start_ms, "end_ms": end_ms})
        item.start_ms = map_time(pieces, start_ms)
        item.end_ms = max(item.start_ms + 100, map_time(pieces, end_ms))
    if not before:
        # 顺手把这个计划的基线记下来，reset 时才能精确还原
        rec.original_items_json = merge_baseline(rec.original_items_json, plan.id, fresh_baseline)

    plan.subtitle_path = str(out_path)
    rec.applied_count = (rec.applied_count or 0) + 1
    db.commit()

    payload = record_payload(rec)
    payload.update(
        {
            "plan_id": plan.id,
            "record_id": rec.id,
            "subtitle_path": str(out_path),
            "cached": True,
            # 绝对时间直接给插件：本地不要再做一次映射，避免计划本来就对齐过时叠两遍
            "items": items_payload(plan),
        }
    )
    return payload


def items_payload(plan: LearningPlan) -> list[dict]:
    return [{"id": it.id, "start_ms": it.start_ms, "end_ms": it.end_ms} for it in plan.items]


def revert_record(db: Session, rec: AlignmentRecord, plan: LearningPlan) -> None:
    """删掉记录，并把所有用过这条记录的计划恢复成原始字幕 / 原始 items 时间。

    记录是「一集」级别的：同一部片可能有多个计划复用过它，只还原请求里的那个
    会把别的计划留在错位状态，所以按基线里出现的 plan_id 一起还原。
    """
    ids: set[int] = set()
    raw = _loads(rec.original_items_json)
    if isinstance(raw, dict):
        ids = {int(k) for k in raw.keys() if str(k).isdigit()}
    ids.add(plan.id)
    for pid in ids:
        target = plan if pid == plan.id else db.get(LearningPlan, pid)
        if target is not None:
            _restore_one(rec, target)
    db.delete(rec)
    db.commit()


def _restore_one(rec: AlignmentRecord, plan: LearningPlan) -> None:
    src = base_srt_path(rec.base_srt or plan.subtitle_path)
    if src.exists():
        plan.subtitle_path = str(src)
    before = baseline_for(rec, plan.id)
    pieces = pieces_from_json(rec.pieces_json)
    for item in plan.items:
        old = before.get(item.id)
        if old:
            item.start_ms = old["start_ms"]
            item.end_ms = old["end_ms"]
        elif pieces:
            # 这个计划没存过基线（例如复用了别的计划的记录）：用逆变换反推
            item.start_ms = unmap_time(pieces, item.start_ms)
            item.end_ms = max(item.start_ms + 100, unmap_time(pieces, item.end_ms))


def unmap_time(pieces: list, ms: float) -> int:
    """仿射逆变换：已经对齐过的时间反推回原始时间（旧库没存基线时兜底）。"""
    if not pieces:
        return round(ms)
    seg = None
    for p in pieces:
        lo_m = p[2] * p[0] + p[3]
        hi_m = p[2] * p[1] + p[3]
        if min(lo_m, hi_m) <= ms <= max(lo_m, hi_m):
            seg = p
            break
    if seg is None:
        seg = pieces[0] if ms < pieces[0][2] * pieces[0][0] + pieces[0][3] else pieces[-1]
    slope = seg[2] or 1.0
    return max(0, round((ms - seg[3]) / slope))


def baseline_for(rec: AlignmentRecord, plan_id: int | None) -> dict[int, dict]:
    """取某次对齐前的 items 时间。存的是 {plan_id: [{id,start_ms,end_ms}]}，
    同一集被多个计划复用时各算各的基线。"""
    data = _loads(rec.original_items_json)
    if data and isinstance(data, dict):
        rows = data.get(str(plan_id)) or []
    else:
        rows = data if isinstance(data, list) else []
    return {int(r["id"]): r for r in rows if isinstance(r, dict) and "id" in r}


def merge_baseline(raw: str | None, plan_id: int, items: list[dict]) -> str:
    data = _loads(raw)
    merged = data if isinstance(data, dict) else {}
    merged[str(plan_id)] = items
    return json.dumps(merged, ensure_ascii=False)


def _loads(raw: str | None):
    try:
        return json.loads(raw or "[]")
    except ValueError:
        return []
