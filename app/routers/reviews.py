from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from .. import llm, srs
from ..database import get_db
from ..models import ReviewLog, ReviewType, User, UserWordState, Word
from ..schemas import PartJudgement, ReviewResult, StateOut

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


@router.get("/reviews/due", response_model=list[StateOut])
def due_reviews(user_id: int, limit: int = 20, db: Session = Depends(get_db)):
    """到期复习队列：不认识的词高优先，其次逾期词，新词按词频排名。"""
    _get_user_or_404(db, user_id)
    return srs.get_due_queue(db, user_id, datetime.now(), limit=limit)


@router.post("/reviews/speech", response_model=ReviewResult)
async def submit_speech(
    user_id: int,
    word_id: int = Form(...),
    target_text: str = Form(""),
    audio: UploadFile = File(..., description="含英文跟读+中文翻译的录音，wav/mp3 等"),
    db: Session = Depends(get_db),
):
    """上传一条录音，大模型分别判断英文跟读与中文翻译，综合推进记忆调度。"""
    _get_user_or_404(db, user_id)
    word = _get_word_or_404(db, word_id)
    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="音频内容为空")
    audio_format = (audio.filename or "").rsplit(".", 1)[-1].lower() or "wav"
    target = target_text or word.word

    try:
        verdict = llm.evaluate_speech(target, word.meaning or "", audio_bytes, audio_format)
    except llm.JudgeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    state = _get_or_create_state(db, user_id, word.id)
    p, m = verdict["pronunciation"], verdict["meaning"]

    log_pronunciation = ReviewLog(
        user_id=user_id,
        word_id=word.id,
        review_type=ReviewType.PRONUNCIATION,
        target_text=target,
        spoken_text=verdict["recognized_english"],
        score=p["score"],
        passed=p["passed"],
        judge_source="llm",
        feedback=p["feedback"],
    )
    log_meaning = ReviewLog(
        user_id=user_id,
        word_id=word.id,
        review_type=ReviewType.MEANING,
        target_text=target,
        user_answer=verdict["recognized_chinese"],
        score=m["score"],
        passed=m["passed"],
        judge_source="llm",
        feedback=m["feedback"],
    )
    db.add_all([log_pronunciation, log_meaning])

    # 两部分都过才算认识；任一不过按不认识处理
    overall_passed = p["passed"] and m["passed"]
    srs.apply_review(state, overall_passed, datetime.now())
    db.commit()
    db.refresh(log_pronunciation)
    db.refresh(log_meaning)

    return ReviewResult(
        log_ids=[log_pronunciation.id, log_meaning.id],
        word_id=word.id,
        recognized_english=verdict["recognized_english"],
        recognized_chinese=verdict["recognized_chinese"],
        pronunciation=PartJudgement(**p),
        meaning=PartJudgement(**m),
        overall_passed=overall_passed,
        know_flag=state.know_flag,
        overall_feedback=verdict["overall_feedback"],
        next_due_at=state.due_at,
        status=state.status,
    )


@router.get("/words", response_model=list[StateOut])
def list_user_words(user_id: int, know_flag: bool | None = None, db: Session = Depends(get_db)):
    """查看该用户已跟踪的单词及最后认识 flag；可按 flag 过滤。"""
    _get_user_or_404(db, user_id)
    query = db.query(UserWordState).filter(UserWordState.user_id == user_id)
    if know_flag is not None:
        query = query.filter(UserWordState.know_flag == know_flag)
    return query.all()
