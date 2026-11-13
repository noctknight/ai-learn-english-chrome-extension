from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from .. import llm, srs
from ..database import get_db
from ..models import ReviewLog, ReviewType, User, UserWordState, Word
from ..schemas import MeaningSubmit, ReviewResult, StateOut

router = APIRouter(prefix="/users/{user_id}", tags=["reviews"])


def _get_user_or_404(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user


def _get_word_or_404(db: Session, word_id: int) -> Word:
    word = db.get(Word, word_id)
    if not word:
        raise HTTPException(status_code=404, detail="单词不存在")
    return word


def _get_or_create_state(db: Session, user_id: int, word_id: int) -> UserWordState:
    state = (
        db.query(UserWordState)
        .filter(UserWordState.user_id == user_id, UserWordState.word_id == word_id)
        .first()
    )
    if state is None:
        state = UserWordState(user_id=user_id, word_id=word_id)
        db.add(state)
        db.flush()
    return state


def _record(db: Session, user_id: int, word: Word, review_type: ReviewType,
            verdict: dict, target_text: str, user_answer: str) -> ReviewResult:
    state = _get_or_create_state(db, user_id, word.id)
    log = ReviewLog(
        user_id=user_id,
        word_id=word.id,
        review_type=review_type,
        target_text=target_text,
        user_answer=user_answer,
        score=verdict["score"],
        passed=verdict["passed"],
        know_flag=verdict["passed"],
        judge_source="llm",
        feedback=verdict["feedback"],
    )
    db.add(log)
    srs.apply_review(state, verdict["passed"], datetime.now())
    db.commit()
    db.refresh(log)
    return ReviewResult(
        log_id=log.id,
        word_id=word.id,
        score=verdict["score"],
        passed=verdict["passed"],
        know_flag=state.know_flag,
        feedback=verdict["feedback"],
        next_due_at=state.due_at,
        status=state.status,
    )


@router.get("/reviews/due", response_model=list[StateOut])
def due_reviews(user_id: int, limit: int = 20, db: Session = Depends(get_db)):
    """到期复习队列：不认识的词高优先，其次逾期词，新词按词频排名。"""
    _get_user_or_404(db, user_id)
    return srs.get_due_queue(db, user_id, datetime.now(), limit=limit)


@router.post("/reviews/pronunciation", response_model=ReviewResult)
async def submit_pronunciation(
    user_id: int,
    word_id: int = Form(...),
    target_text: str = Form(""),
    audio: UploadFile = File(..., description="用户朗读录音，wav/mp3/webm 等"),
    db: Session = Depends(get_db),
):
    """上传朗读音频，由支持语音模态的大模型直接判断。"""
    _get_user_or_404(db, user_id)
    word = _get_word_or_404(db, word_id)
    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="音频内容为空")
    audio_format = (audio.filename or "").rsplit(".", 1)[-1].lower() or "wav"
    target = target_text or word.word
    try:
        verdict = llm.evaluate_pronunciation(target, audio_bytes, audio_format)
    except llm.JudgeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return _record(db, user_id, word, ReviewType.PRONUNCIATION, verdict, target, "")


@router.post("/reviews/meaning", response_model=ReviewResult)
def submit_meaning(user_id: int, payload: MeaningSubmit, db: Session = Depends(get_db)):
    """提交含义解释/造句，由大模型判断理解是否正确。"""
    _get_user_or_404(db, user_id)
    word = _get_word_or_404(db, payload.word_id)
    try:
        verdict = llm.evaluate_meaning(word.word, word.meaning or "", payload.user_answer)
    except llm.JudgeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return _record(db, user_id, word, ReviewType.MEANING, verdict, word.word, payload.user_answer)


@router.get("/words", response_model=list[StateOut])
def list_user_words(user_id: int, know_flag: bool | None = None, db: Session = Depends(get_db)):
    """查看该用户已跟踪的单词及最后认识 flag；可按 flag 过滤。"""
    _get_user_or_404(db, user_id)
    query = db.query(UserWordState).filter(UserWordState.user_id == user_id)
    if know_flag is not None:
        query = query.filter(UserWordState.know_flag == know_flag)
    return query.all()
