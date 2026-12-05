"""学习者档案：一台机器上多个小朋友各一份，学习计划和记录彼此隔离。"""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..learning.profile import LEVEL_LABELS
from ..models import (
    LearningMemory, LearningPlan, PlanItem, StudyEvent, StudySession, User,
)
from ..schemas import ProfileCreate, ProfileSummary, ProfileUpdate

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
