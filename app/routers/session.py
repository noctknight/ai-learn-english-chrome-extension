"""观看学习会话：开始会话、提交跟读评分、结束会话。"""
import json
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from .. import llm
from ..database import get_db
from ..models import LearningPlan, PlanItem, StudySession
from ..schemas_plan import (AttemptResult, PlanItemOut, SessionEndOut, SessionStartOut)
from ..worker.local_worker import enqueue_study_event

router = APIRouter(tags=["sessions"])


def _item_out(item: PlanItem) -> PlanItemOut:
    return PlanItemOut(
        id=item.id, seq=item.seq, start_ms=item.start_ms, end_ms=item.end_ms,
        english=item.english, chinese=item.chinese,
        focus_words=json.loads(item.focus_words or "[]"),
        reason=item.reason, best_score=item.best_score,
        attempts=item.attempts, done=item.done,
    )


@router.post("/plans/{plan_id}/start", response_model=SessionStartOut)
def start_session(plan_id: int, user_id: int | None = None, db: Session = Depends(get_db)):
    """创建学习会话，一次性返回计划全部句子与已有进度（插件本地按时间轴触发暂停）。"""
    plan = db.get(LearningPlan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="计划不存在")

    session = StudySession(user_id=user_id, plan_id=plan.id)
    db.add(session)
    plan.status = "learning"
    db.commit()
    db.refresh(session)

    return SessionStartOut(
        session_id=session.id,
        plan_id=plan.id,
        title=plan.title,
        items=[_item_out(i) for i in plan.items],
    )


@router.post("/sessions/{session_id}/attempt", response_model=AttemptResult)
async def submit_attempt(
    session_id: int,
    plan_item_id: int = Form(...),
    study_ms: int = Form(0),
    audio: UploadFile = File(..., description="用户跟读录音"),
    db: Session = Depends(get_db),
):
    """上传跟读录音：音频模型评分，即时更新计划项，事件交给 self-host worker 落盘。"""
    session = db.get(StudySession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    item = db.get(PlanItem, plan_item_id)
    if not item or item.plan_id != session.plan_id:
        raise HTTPException(status_code=404, detail="计划项不存在")

    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="音频内容为空")
    audio_format = (audio.filename or "").rsplit(".", 1)[-1].lower() or "wav"

    try:
        verdict = llm.evaluate_speech(item.english, audio_bytes, audio_format)
    except llm.JudgeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    passed = verdict["pronunciation"]["passed"] and verdict["meaning"]["passed"]
    score = round((verdict["pronunciation"]["score"] + verdict["meaning"]["score"]) / 2)

    item.attempts += 1
    item.best_score = max(item.best_score, score)
    item.done = bool(item.done or passed)
    session.watched_ms += max(0, study_ms)
    session.total_score += score
    session.passed_items += 1 if passed else 0
    db.commit()

    enqueue_study_event(
        session_id=session.id,
        plan_item_id=item.id,
        action="read",
        score=score,
        passed=passed,
        study_ms=max(0, study_ms),
        recognized_english=verdict["recognized_english"],
        feedback=verdict["overall_feedback"],
    )

    return AttemptResult(
        plan_item_id=item.id,
        score=score,
        passed=passed,
        best_score=item.best_score,
        done=item.done,
        recognized_english=verdict["recognized_english"],
        recognized_chinese=verdict["recognized_chinese"],
        pronunciation_feedback=verdict["pronunciation"]["feedback"],
        meaning_feedback=verdict["meaning"]["feedback"],
        overall_feedback=verdict["overall_feedback"],
    )


@router.post("/sessions/{session_id}/end", response_model=SessionEndOut)
def end_session(session_id: int, db: Session = Depends(get_db)):
    session = db.get(StudySession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    session.ended_at = datetime.now()
    session.status = "ended"

    plan = db.get(LearningPlan, session.plan_id)
    if plan and plan.items and all(i.done for i in plan.items):
        plan.status = "done"
    db.commit()

    return SessionEndOut(
        session_id=session.id,
        watched_ms=session.watched_ms,
        total_score=session.total_score,
        passed_items=session.passed_items,
        ended_at=session.ended_at,
    )
