"""句子复习的存取层：写回记忆状态、取到期句子、给周报排下周复习量。"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import LearningMemory, PlanItem, SentenceReview, StudySession
from . import fsrs


def _now() -> datetime:
    return datetime.now()


def record(db: Session, *, user_id: int | None, english: str, chinese: str = "",
           movie: str = "", plan_item_id: int | None = None, score: int,
           now: datetime | None = None) -> SentenceReview | None:
    """跟读完一句后写回记忆状态（通过与否都写：答错正是复习排期的输入）。"""
    key = fsrs.normalize(english)
    if not key:
        return None
    now = now or _now()

    row = (
        db.query(SentenceReview)
        .filter(SentenceReview.user_id == user_id, SentenceReview.english_norm == key)
        .one_or_none()
    )
    state = fsrs.ReviewState()
    if row is not None:
        state = fsrs.ReviewState(
            stability=row.stability or fsrs.MIN_STABILITY_DAYS,
            difficulty=row.difficulty or 5.0,
            reps=row.reps or 0,
            lapses=row.lapses or 0,
            last_score=row.last_score or 0,
            last_at=row.last_at,
            due_at=row.due_at,
        )
    else:
        row = SentenceReview(user_id=user_id, english_norm=key)
        db.add(row)

    nxt = fsrs.review(state, score, now)
    row.english = english[:512]
    row.chinese = (chinese or row.chinese or "")[:512]
    row.movie = (movie or row.movie or "")[:128]
    if plan_item_id is not None:
        row.plan_item_id = plan_item_id
    row.stability = nxt.stability
    row.difficulty = nxt.difficulty
    row.reps = nxt.reps
    row.lapses = nxt.lapses
    row.last_score = nxt.last_score
    row.last_at = nxt.last_at
    row.due_at = nxt.due_at
    db.add(row)
    return row


def due_rows(db: Session, user_id: int | None, now: datetime | None = None) -> list[SentenceReview]:
    """已到期的句子（按逾期最久优先）。"""
    now = now or _now()
    return (
        db.query(SentenceReview)
        .filter(
            SentenceReview.user_id == user_id,
            SentenceReview.due_at.isnot(None),
            SentenceReview.due_at <= now,
        )
        .order_by(SentenceReview.due_at.asc())
        .all()
    )


def due_item_map(db: Session, user_id: int | None, items: list[PlanItem],
                 now: datetime | None = None) -> dict[int, SentenceReview]:
    """把到期的复习句子映射到当前计划里的同一句（按归一化英文对齐）。"""
    if not items:
        return {}
    wanted = {fsrs.normalize(i.english): i.id for i in items}
    out: dict[int, SentenceReview] = {}
    for row in due_rows(db, user_id, now):
        item_id = wanted.get(row.english_norm)
        if item_id is not None:
            out[item_id] = row
    return out


def stats(db: Session, user_id: int | None, now: datetime | None = None) -> dict:
    now = now or _now()
    rows = db.query(SentenceReview).filter(SentenceReview.user_id == user_id).all()
    due = [r for r in rows if r.due_at and r.due_at <= now]
    stabilities = [r.stability for r in rows if r.stability]
    return {
        "tracked": len(rows),
        "due": len(due),
        "due_today": len([r for r in due if (r.due_at or now).date() == now.date()]),
        "avg_stability": round(sum(stabilities) / len(stabilities), 2) if stabilities else 0.0,
        "lapses": sum(r.lapses or 0 for r in rows),
    }


def _recent_new_per_day(db: Session, user_id: int | None, now: datetime, days: int = 14) -> int:
    """最近两周平均每天新学几句，作为下周「新句」预算；没数据时按 5 句起步。"""
    since = now - timedelta(days=days)
    row = (
        db.query(
            func.count(LearningMemory.id).label("learned"),
            func.count(func.distinct(func.date(LearningMemory.created_at))).label("active_days"),
        )
        .join(StudySession, StudySession.id == LearningMemory.session_id)
        .filter(StudySession.user_id == user_id, LearningMemory.created_at >= since)
        .one()
    )
    learned, active_days = int(row.learned or 0), int(row.active_days or 0)
    if not learned or not active_days:
        return 5
    return max(3, min(10, round(learned / max(1, active_days))))


def next_week_plan(db: Session, user_id: int | None, now: datetime | None = None,
                   days: int = 7, new_per_day: int | None = None) -> list[dict]:
    """下周每天要复习多少、新学多少：复习量来自 FSRS 的 due_at，新句量来自最近节奏。"""
    now = now or _now()
    rows = db.query(SentenceReview).filter(SentenceReview.user_id == user_id).all()
    buckets = fsrs.bucket_due([r.due_at for r in rows], now, days=days + 1)  # [0] 是今天/逾期
    if new_per_day is None:
        new_per_day = _recent_new_per_day(db, user_id, now)

    out = []
    for offset in range(days):
        # 计划从明天开始：今天的逾期句统一并入第一格，别让它消失在「今天已过」
        day = (now + timedelta(days=offset + 1)).date()
        due = buckets[offset + 1] + (buckets[0] if offset == 0 else 0)
        new = new_per_day
        out.append({
            "date": day.isoformat(),
            "weekday": "一二三四五六日"[day.weekday()],
            "due": due,
            "new": new,
            "total": due + new,
            "is_weekend": day.weekday() >= 5,
        })
    return out
