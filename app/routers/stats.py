from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import srs
from ..database import get_db
from ..models import User, UserWordState, Word, WordStatus
from ..schemas import StatsOut

router = APIRouter(prefix="/users/{user_id}", tags=["stats"])


@router.get("/stats", response_model=StatsOut)
def get_stats(user_id: int, db: Session = Depends(get_db)):
    if not db.get(User, user_id):
        raise HTTPException(status_code=404, detail="用户不存在")

    states = db.query(UserWordState).filter(UserWordState.user_id == user_id).all()
    now = datetime.now()
    recalls = [srs.recall_probability(s, now) for s in states]

    return StatsOut(
        total_words=db.query(Word).count(),
        tracked_words=len(states),
        known_words=sum(1 for s in states if s.know_flag),
        unknown_words=sum(1 for s in states if not s.know_flag),
        mastered_words=sum(1 for s in states if s.status == WordStatus.MASTERED),
        due_now=sum(1 for s in states if s.due_at and s.due_at <= now),
        average_recall_probability=round(sum(recalls) / len(recalls), 3) if recalls else 1.0,
    )
