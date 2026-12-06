"""观看学习会话：开始会话、提交跟读评分、结束会话。"""
import json
from datetime import datetime

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from .. import llm
from ..agent import coach
from ..database import get_db
from ..deps import current_profile
from ..learning import reviews, validity
from ..learning.levels import get_brief
from ..models import (
    LearningMemory, LearningPlan, PlanItem, SentenceReview, StudySession, User,
)
from ..schemas_plan import (
    AttemptResult, PlanItemOut, SessionEndIn, SessionEndOut, SessionStartIn, SessionStartOut,
    SessionSummaryOut, SessionWatchedIn, SummaryItem, WordAttemptResult,
)
from ..worker.local_worker import enqueue_study_event

router = APIRouter(tags=["sessions"])


def _item_out(item: PlanItem, is_review: bool = False) -> PlanItemOut:
    return PlanItemOut(
        id=item.id, seq=item.seq, start_ms=item.start_ms, end_ms=item.end_ms,
        english=item.english, chinese=item.chinese,
        focus_words=json.loads(item.focus_words or "[]"),
        reason=item.reason, best_score=item.best_score,
        attempts=item.attempts, done=item.done, is_review=is_review,
    )


@router.post("/plans/{plan_id}/start", response_model=SessionStartOut)
def start_session(plan_id: int, user_id: int | None = None,
                  payload: SessionStartIn | None = Body(None),
                  db: Session = Depends(get_db),
                  profile: User | None = Depends(current_profile)):
    """创建学习会话，返回全部句子 + 今天这一段的时间窗（插件按窗口触发暂停）。

    `duration_minutes` 是家长设定的「今天看多久」：窗口从上次没学完的那句开始，
    到 `start + duration` 截止，窗口外的句子不触发学习。窗口只影响今天这一段，
    不写进计划本身，明天进来会从新的 resuming 点算。
    """
    plan = db.get(LearningPlan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="计划不存在")
    # 别让 A 档案拿到 B 档案的计划：带档案头就必须对得上
    if profile is not None and plan.user_id != profile.id:
        raise HTTPException(status_code=404, detail="这个计划属于另一个学习者")

    items = sorted(plan.items, key=lambda i: i.start_ms)
    pending = [i for i in items if not i.done]
    resume_item = pending[0] if pending else (items[0] if items else None)
    start_ms = None
    if payload is not None and payload.start_ms is not None:
        start_ms = max(0, int(payload.start_ms))
    elif resume_item is not None:
        start_ms = resume_item.start_ms
    else:
        start_ms = 0

    last_end = items[-1].end_ms if items else start_ms
    minutes = payload.duration_minutes if payload is not None else None
    if minutes:
        end_ms = min(start_ms + max(1, int(minutes)) * 60_000, last_end + 60_000)
    else:
        end_ms = last_end + 60_000
    if end_ms <= start_ms:
        start_ms, end_ms = 0, last_end + 60_000

    # 会话归属跟着计划走：同一台机器上的多个档案，学习记录天然分开
    session = StudySession(user_id=plan.user_id if plan.user_id is not None else user_id,
                           plan_id=plan.id, window_start_ms=start_ms, window_end_ms=end_ms)
    db.add(session)
    plan.status = "learning"
    db.commit()
    db.refresh(session)

    due_map = reviews.due_item_map(db, plan.user_id, items)

    return SessionStartOut(
        session_id=session.id,
        plan_id=plan.id,
        title=plan.title,
        items=[_item_out(i, is_review=i.id in due_map) for i in items],
        window_start_ms=start_ms,
        window_end_ms=end_ms,
        resume_item_id=resume_item.id if resume_item else None,
    )


@router.post("/sessions/{session_id}/window", response_model=SessionStartOut)
def extend_window(session_id: int, extra_minutes: int = Body(15, embed=True),
                  db: Session = Depends(get_db)):
    """「再看一会儿」：把今天的窗口往后延，最多延到计划最后一句。"""
    session = db.get(StudySession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    plan = db.get(LearningPlan, session.plan_id)
    items = sorted(plan.items, key=lambda i: i.start_ms) if plan else []
    last_end = items[-1].end_ms if items else (session.window_end_ms or 0)
    start = session.window_start_ms if session.window_start_ms is not None else 0
    end = (session.window_end_ms if session.window_end_ms is not None else last_end) + \
        max(1, int(extra_minutes)) * 60_000
    session.window_end_ms = min(end, last_end + 60_000)
    db.commit()
    return SessionStartOut(
        session_id=session.id,
        plan_id=session.plan_id,
        title=plan.title if plan else "",
        items=[_item_out(i) for i in items],
        window_start_ms=start,
        window_end_ms=session.window_end_ms,
        resume_item_id=None,
    )


@router.post("/sessions/{session_id}/attempt", response_model=AttemptResult)
async def submit_attempt(
    session_id: int,
    plan_item_id: int = Form(...),
    study_ms: int = Form(0),
    voiced_ratio: float | None = Form(None, description="有声帧占比，前端 VAD 统计，用于判无效跟读"),
    audio: UploadFile = File(..., description="用户跟读录音"),
    db: Session = Depends(get_db),
):
    """上传跟读录音：音频模型评分，即时更新计划项，事件交给 self-host worker 落盘。"""
    session = db.get(StudySession, session_id)
    item = db.get(PlanItem, plan_item_id)
    if not item:
        raise HTTPException(status_code=404, detail="计划项不存在")
    # 会话可能早就失效（清过数据 / 换过 db / 服务重装）：按计划项补建一个，别让用户白读一遍
    if not session or session.plan_id != item.plan_id:
        owner = db.get(LearningPlan, item.plan_id).user_id if item.plan_id else None
        session = StudySession(user_id=owner, plan_id=item.plan_id)
        db.add(session)
        db.commit()
        db.refresh(session)

    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="音频内容为空")
    audio_format = (audio.filename or "").rsplit(".", 1)[-1].lower() or "wav"

    try:
        base = coach.listen(item.english, audio_bytes, audio_format)
    except llm.JudgeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    # 无效跟读（杂音/背景声/还没念完就被打断）：不评分、不记录、不推进度，让前端重录
    invalid = validity.judge(item.english, base, max(0, study_ms), voiced_ratio)
    if invalid:
        return AttemptResult(
            plan_item_id=item.id, session_id=session.id, complete=base["complete"], score=0, grade="retry",
            passed=False, best_score=item.best_score, done=item.done,
            recognized_english=base["recognized_english"],
            recognized_chinese=base["recognized_chinese"],
            accuracy=base["accuracy"], fluency=base["fluency"],
            pronunciation=base["pronunciation"], prosody=base["prosody"],
            corrections=[], overall_feedback=invalid["hint"],
            invalid=True, invalid_reason=invalid["reason"],
        )

    verdict = coach.decide(db, session.id, item.english, base)

    score = verdict["score"]
    grade = verdict["grade"]
    passed = score >= 60

    item.attempts += 1
    item.best_score = max(item.best_score, score)
    item.done = bool(item.done or passed)
    session.watched_ms += max(0, study_ms)
    session.total_score += score
    session.passed_items += 1 if passed else 0

    # 学习要点（命中缓存时几乎不耗时）与记忆落库
    try:
        brief = get_brief(db, item.english, item.chinese)
    except Exception:
        brief = {"cefr": "", "ielts": "", "gre_words": [], "words": [], "grammar": []}

    db.add(LearningMemory(
        plan_id=item.plan_id, plan_item_id=item.id, session_id=session.id,
        english=item.english, chinese=item.chinese,
        cefr=brief["cefr"], ielts=brief["ielts"],
        gre_words=json.dumps(brief["gre_words"], ensure_ascii=False),
        words_json=json.dumps(brief["words"], ensure_ascii=False),
        grammar_json=json.dumps(brief["grammar"], ensure_ascii=False),
        corrections_json=json.dumps(verdict["corrections"], ensure_ascii=False),
        score=score, grade=grade, passed=passed, study_ms=max(0, study_ms),
    ))
    plan = db.get(LearningPlan, item.plan_id)
    reviews.record(
        db, user_id=session.user_id, english=item.english, chinese=item.chinese,
        movie=plan.title if plan else "", plan_item_id=item.id, score=score,
    )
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
        plan_item_id=item.id, session_id=session.id, complete=True, score=score, grade=grade,
        passed=passed, best_score=item.best_score, done=item.done,
        recognized_english=verdict["recognized_english"],
        recognized_chinese=verdict["recognized_chinese"],
        accuracy=verdict["accuracy"], fluency=verdict["fluency"],
        pronunciation=verdict["pronunciation"], prosody=verdict["prosody"],
        corrections=verdict["corrections"],
        level={"cefr": brief["cefr"], "ielts": brief["ielts"], "gre_words": brief["gre_words"]},
        words=brief["words"], grammar=brief["grammar"],
        overall_feedback=verdict["overall_feedback"],
    )


@router.post("/sessions/{session_id}/word", response_model=WordAttemptResult)
async def submit_word(
    session_id: int,
    plan_item_id: int = Form(...),
    word: str = Form(...),
    study_ms: int = Form(0),
    voiced_ratio: float | None = Form(None),
    audio: UploadFile = File(..., description="用户跟读单词的录音"),
    db: Session = Depends(get_db),
):
    """单词级跟读：先学单词阶段用，只判这一个词念对没念对，不动句子进度。"""
    session = db.get(StudySession, session_id)
    item = db.get(PlanItem, plan_item_id)
    if not item:
        raise HTTPException(status_code=404, detail="计划项不存在")
    if not session or session.plan_id != item.plan_id:
        owner = db.get(LearningPlan, item.plan_id).user_id if item.plan_id else None
        session = StudySession(user_id=owner, plan_id=item.plan_id)
        db.add(session)
        db.commit()
        db.refresh(session)
    word = (word or "").strip()
    if not word:
        raise HTTPException(status_code=400, detail="单词为空")

    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="音频内容为空")
    audio_format = (audio.filename or "").rsplit(".", 1)[-1].lower() or "wav"

    try:
        base = coach.listen_word(word, audio_bytes, audio_format)
    except llm.JudgeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    invalid = validity.judge_word(word, base, max(0, study_ms), voiced_ratio)
    if invalid:
        return WordAttemptResult(
            word=word, session_id=session.id, complete=base["complete"], score=0, grade="retry", passed=False,
            recognized_english=base["recognized_english"],
            accuracy=base["accuracy"], fluency=base["fluency"],
            pronunciation=base["pronunciation"], prosody=base["prosody"],
            corrections=[], overall_feedback=invalid["hint"],
            invalid=True, invalid_reason=invalid["reason"],
        )

    verdict = base
    return WordAttemptResult(
        word=word,
        session_id=session.id,
        complete=verdict["complete"],
        score=verdict["score"],
        grade=verdict["grade"],
        passed=verdict["complete"] and verdict["score"] >= 60,
        recognized_english=verdict["recognized_english"],
        accuracy=verdict["accuracy"],
        fluency=verdict["fluency"],
        pronunciation=verdict["pronunciation"],
        prosody=verdict["prosody"],
        corrections=verdict["corrections"],
        overall_feedback=verdict["overall_feedback"],
    )


@router.get("/sessions/{session_id}/summary", response_model=SessionSummaryOut)
def session_summary(session_id: int, db: Session = Depends(get_db)):
    """收尾小结：今天这一段学了哪几句、各自多少分，顺便报一下到期待复习的量。"""
    session = db.get(StudySession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    rows = (
        db.query(LearningMemory, PlanItem.start_ms)
        .join(PlanItem, PlanItem.id == LearningMemory.plan_item_id)
        .filter(LearningMemory.session_id == session_id)
        .order_by(PlanItem.start_ms)
        .all()
    )
    items = [
        SummaryItem(
            plan_item_id=mem.plan_item_id, english=mem.english, chinese=mem.chinese,
            score=mem.score, passed=mem.passed, start_ms=start_ms or 0,
        )
        for mem, start_ms in rows
    ]
    scores = [i.score for i in items]
    stat = reviews.stats(db, session.user_id)
    plan = db.get(LearningPlan, session.plan_id)
    latest = (
        db.query(SentenceReview.due_at)
        .filter(SentenceReview.user_id == session.user_id, SentenceReview.due_at.isnot(None))
        .order_by(SentenceReview.due_at.asc())
        .first()
    )

    return SessionSummaryOut(
        session_id=session.id,
        title=plan.title if plan else "",
        minutes=round(session.watched_ms / 60000),
        learned=len(items),
        passed=sum(1 for i in items if i.passed),
        avg_score=round(sum(scores) / len(scores), 1) if scores else 0.0,
        items=items,
        due_review=stat["due"],
        next_due=latest[0].date().isoformat() if latest and latest[0] else None,
    )


@router.post("/sessions/{session_id}/watched")
def record_watched(session_id: int, payload: SessionWatchedIn, db: Session = Depends(get_db)):
    """记「今天陪着看了多久」，只增不减；到点收尾时先报一次，家长直接关页也不丢时长。"""
    session = db.get(StudySession, session_id)
    if not session:
        return {"session_id": session_id, "watched_ms": 0}
    session.watched_ms = max(session.watched_ms, max(0, int(payload.watched_ms)))
    db.commit()
    return {"session_id": session.id, "watched_ms": session.watched_ms}


@router.post("/sessions/{session_id}/end", response_model=SessionEndOut)
def end_session(session_id: int, payload: SessionEndIn | None = Body(None),
                db: Session = Depends(get_db)):
    session = db.get(StudySession, session_id)
    if not session:      # 会话已被清理：当作正常结束，不要在前端弹红字
        return SessionEndOut(session_id=session_id, watched_ms=0, total_score=0,
                             passed_items=0, ended_at=datetime.now())
    # 跟读只累加几十秒，周报要的是「今天陪着看了多久」：取窗口时长与已累计的较大值
    if payload is not None and payload.watched_ms > 0:
        session.watched_ms = max(session.watched_ms, int(payload.watched_ms))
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
