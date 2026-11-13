from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import srs
from ..database import get_db
from ..models import ReviewLog, ReviewType, User, UserWordState, Word
from ..schemas import LearningRecordRequest, LearningRecordResponse, RecordedState

router = APIRouter(prefix="/users/{user_id}", tags=["learning"])


def _get_user_or_404(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user


def _upsert_word(db: Session, text: str) -> Word:
    text = text.strip().lower()
    word = db.query(Word).filter(Word.word == text).first()
    if word:
        return word
    next_rank = (db.query(Word).count() + 1)
    word = Word(word=text, rank=next_rank)
    db.add(word)
    db.flush()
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


@router.post("/learning/records", response_model=LearningRecordResponse)
def record_learning(user_id: int, payload: LearningRecordRequest, db: Session = Depends(get_db)):
    """把本次学习的对错归因到重点词汇，写日志并推进每个词的记忆调度。"""
    _get_user_or_404(db, user_id)
    now = datetime.now()
    states_out: list[RecordedState] = []

    for target in payload.targets:
        if not target.word.strip():
            continue
        word = _upsert_word(db, target.word)
        state = _get_or_create_state(db, user_id, word.id)

        db.add(
            ReviewLog(
                user_id=user_id,
                word_id=word.id,
                review_type=ReviewType.MEANING,
                target_text=word.word,
                user_answer=target.detail,
                score=100 if target.correct else 0,
                passed=target.correct,
                know_flag=target.correct,
                judge_source="llm",
                feedback=target.detail,
            )
        )
        srs.apply_review(state, target.correct, now)
        states_out.append(
            RecordedState(word=word.word, know_flag=state.know_flag,
                          status=state.status, next_due_at=state.due_at)
        )

    db.commit()
    return LearningRecordResponse(recorded=len(states_out), states=states_out)
