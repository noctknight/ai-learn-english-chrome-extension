"""学习者档案：一台机器上多个小朋友各一份，学习计划和记录彼此隔离。"""
import json
import uuid
from collections import Counter
from datetime import datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..learning import reviews
from ..learning.profile import LEVEL_LABELS
from ..models import (
    LearningMemory, LearningPlan, PlanItem, StudyEvent, StudySession, User,
)
from ..schemas import ProfileCreate, ProfileSummary, ProfileUpdate
from ..schemas_plan import NextWeekDay, ReportDay, ReportOut, WeakWord

router = APIRouter(prefix="/profiles", tags=["profiles"])


def _summary(db: Session, user: User) -> dict:
    plan_count = db.query(func.count(LearningPlan.id)).filter(
        LearningPlan.user_id == user.id
    ).scalar() or 0
    return {
        "id": user.id,
        "name": user.name or f"学习者 {user.id}",
        "age": user.age,
        "english_level": user.english_level or "beginner",
        "level_label": LEVEL_LABELS.get(user.english_level or "beginner", "初级"),
        "new_per_day": user.new_per_day,
        "plan_count": int(plan_count),
        "created_at": user.created_at,
    }


@router.get("", response_model=list[ProfileSummary])
def list_profiles(db: Session = Depends(get_db)):
    users = db.query(User).order_by(User.id).all()
    return [_summary(db, u) for u in users]


@router.post("", response_model=ProfileSummary, status_code=201)
def create_profile(payload: ProfileCreate, db: Session = Depends(get_db)):
    """新建档案。第一个档案会顺手认领之前没有归属的计划与学习记录。"""
    first = db.query(func.count(User.id)).scalar() == 0
    user = User(
        external_id=f"local-{uuid.uuid4().hex[:12]}",
        name=payload.name.strip(),
        age=payload.age,
        english_level=payload.english_level,
        new_per_day=payload.new_per_day or None,
    )
    db.add(user)
    db.flush()

    if first:
        # 老版本没有档案概念，数据 user_id 为空；第一个档案认领掉，历史学习进度不丢
        db.query(LearningPlan).filter(LearningPlan.user_id.is_(None)).update(
            {LearningPlan.user_id: user.id}, synchronize_session=False
        )
        db.query(StudySession).filter(StudySession.user_id.is_(None)).update(
            {StudySession.user_id: user.id}, synchronize_session=False
        )

    db.commit()
    db.refresh(user)
    return _summary(db, user)


@router.get("/{profile_id}", response_model=ProfileSummary)
def get_profile(profile_id: int, db: Session = Depends(get_db)):
    user = db.get(User, profile_id)
    if not user:
        raise HTTPException(status_code=404, detail="档案不存在")
    return _summary(db, user)


@router.patch("/{profile_id}", response_model=ProfileSummary)
def update_profile(profile_id: int, payload: ProfileUpdate, db: Session = Depends(get_db)):
    user = db.get(User, profile_id)
    if not user:
        raise HTTPException(status_code=404, detail="档案不存在")
    if payload.name is not None:
        user.name = payload.name.strip()
    if payload.age is not None:
        user.age = payload.age
    if payload.english_level is not None:
        user.english_level = payload.english_level
    if "new_per_day" in payload.model_fields_set:
        user.new_per_day = payload.new_per_day or None      # 0 = 交回自动
    db.commit()
    db.refresh(user)
    return _summary(db, user)


@router.delete("/{profile_id}", status_code=204)
def delete_profile(profile_id: int, db: Session = Depends(get_db)):
    """删除档案连同它的计划、学习记录；词库是公共的，不删。"""
    user = db.get(User, profile_id)
    if not user:
        raise HTTPException(status_code=404, detail="档案不存在")

    plan_ids = [p.id for p in db.query(LearningPlan.id).filter(
        LearningPlan.user_id == profile_id
    ).all()]
    if plan_ids:
        session_ids = [s.id for s in db.query(StudySession.id).filter(
            StudySession.plan_id.in_(plan_ids)
        ).all()]
        if session_ids:
            db.query(StudyEvent).filter(StudyEvent.session_id.in_(session_ids)).delete(
                synchronize_session=False
            )
            db.query(LearningMemory).filter(
                LearningMemory.session_id.in_(session_ids)
            ).delete(synchronize_session=False)
        db.query(StudySession).filter(StudySession.plan_id.in_(plan_ids)).delete(
            synchronize_session=False
        )
        db.query(PlanItem).filter(PlanItem.plan_id.in_(plan_ids)).delete(
            synchronize_session=False
        )
        db.query(LearningPlan).filter(LearningPlan.id.in_(plan_ids)).delete(
            synchronize_session=False
        )

    db.delete(user)
    db.commit()


@router.get("/{profile_id}/progress")
def profile_progress(profile_id: int, db: Session = Depends(get_db)):
    """一个档案的整体进度：计划数、总句数、已学完句数，给设置页展示。"""
    user = db.get(User, profile_id)
    if not user:
        raise HTTPException(status_code=404, detail="档案不存在")
    plans = db.query(LearningPlan).filter(LearningPlan.user_id == user.id).all()
    plan_ids = [p.id for p in plans]
    total = done = 0
    if plan_ids:
        total = db.query(func.count(PlanItem.id)).filter(
            PlanItem.plan_id.in_(plan_ids)
        ).scalar() or 0
        done = db.query(func.count(PlanItem.id)).filter(
            PlanItem.plan_id.in_(plan_ids), PlanItem.done.is_(True)
        ).scalar() or 0
    return {"plans": len(plans), "items": int(total), "done": int(done)}


@router.get("/{profile_id}/report", response_model=ReportOut)
def profile_report(profile_id: int, days: int = 7, db: Session = Depends(get_db)):
    """家长周报：过去 N 天学了多少、平均分多少，以及按记忆曲线算出来的下周复习计划。

    复习量来自 `sentence_reviews.due_at`：哪天到期就排到哪天，逾期统一算到第一天。
    """
    user = db.get(User, profile_id)
    if not user:
        raise HTTPException(status_code=404, detail="档案不存在")
    days = max(1, min(31, int(days)))
    now = datetime.now()
    start_day = (now - timedelta(days=days - 1)).date()
    since = datetime.combine(start_day, time.min)

    sessions = (
        db.query(StudySession)
        .filter(StudySession.user_id == user.id, StudySession.started_at >= since)
        .all()
    )
    session_ids = [s.id for s in sessions]
    memories = (
        db.query(LearningMemory)
        .filter(LearningMemory.session_id.in_(session_ids))
        .all()
        if session_ids else []
    )

    daily: dict[str, dict] = {}
    for offset in range(days):
        day = (start_day + timedelta(days=offset)).isoformat()
        daily[day] = {"date": day, "sessions": 0, "watched_minutes": 0,
                      "learned": 0, "passed": 0, "score_sum": 0}

    for ses in sessions:
        day = (ses.started_at or now).date().isoformat()
        if day in daily:
            daily[day]["sessions"] += 1
            daily[day]["watched_minutes"] += round((ses.watched_ms or 0) / 60000)

    for mem in memories:
        day = (mem.created_at or now).date().isoformat()
        if day in daily:
            daily[day]["learned"] += 1
            daily[day]["passed"] += 1 if mem.passed else 0
            daily[day]["score_sum"] += mem.score or 0

    rows = []
    for day in sorted(daily):
        d = daily[day]
        rows.append(ReportDay(
            date=d["date"], sessions=d["sessions"], watched_minutes=d["watched_minutes"],
            learned=d["learned"], passed=d["passed"],
            avg_score=round(d["score_sum"] / d["learned"], 1) if d["learned"] else 0.0,
        ))

    total_scores = [m.score or 0 for m in memories]
    stat = reviews.stats(db, user.id, now)
    # 家长在页面/周报里设的「每天新句」优先，没设就按最近 14 天的实际速度
    auto_new = reviews._recent_new_per_day(db, user.id, now)
    week = reviews.next_week_plan(db, user.id, now, days=7,
                                  new_per_day=user.new_per_day or None)

    # 弱词口径：没念好的句子里的重点词——比「单词评分」粗，但确实能反映卡在哪
    weak: Counter = Counter()
    for mem in memories:
        if (mem.score or 0) >= 60:
            continue
        try:
            for word in json.loads(mem.words_json or "[]"):
                key = (word.get("word") or "").strip().lower()
                if key:
                    weak[key] += 1
        except json.JSONDecodeError:
            continue

    return ReportOut(
        profile_id=user.id,
        name=user.name or f"学习者 {user.id}",
        days=days,
        start_date=start_day.isoformat(),
        end_date=now.date().isoformat(),
        total_minutes=sum(r.watched_minutes for r in rows),
        total_sessions=len(sessions),
        total_learned=len(memories),
        total_passed=sum(1 for m in memories if m.passed),
        avg_score=round(sum(total_scores) / len(total_scores), 1) if total_scores else 0.0,
        active_days=sum(1 for r in rows if r.learned or r.sessions),
        due_now=stat["due"],
        tracked_sentences=stat["tracked"],
        avg_stability=stat["avg_stability"],
        daily=rows,
        next_week=[NextWeekDay(**d) for d in week],
        next_week_due=sum(d["due"] for d in week),
        next_week_new=sum(d["new"] for d in week),
        new_per_day=(user.new_per_day or auto_new),
        new_per_day_auto=(user.new_per_day is None),
        weak_words=[WeakWord(word=w, count=c) for w, c in weak.most_common(8)],
        note=("下周有 %d 句到期要复习，按每天 %d 句新内容排（%s）；复习量来自记忆曲线的到期日。"
              % (sum(d["due"] for d in week), week[0]["new"] if week else 0,
                 "家长设定" if user.new_per_day else "按最近速度自动算")),
    )
