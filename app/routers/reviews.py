from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import srs
from ..database import get_db
from ..models import User, UserWordState
from ..schemas import StateOut

router = APIRouter(prefix="/users/{user_id}", tags=["reviews"])


def _get_user_or_404(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user


@router.get("/reviews/due", response_model=list[StateOut])
def due_reviews(user_id: int, limit: int = 20, db: Session = Depends(get_db)):
    """到期复习队列：不认识的词高优先，其次逾期词，新词按词频排名。"""
    _get_user_or_404(db, user_id)
    return srs.get_due_queue(db, user_id, datetime.now(), limit=limit)


@router.get("/words", response_model=list[StateOut])
def list_user_words(user_id: int, know_flag: bool | None = None, db: Session = Depends(get_db)):
    """查看该用户已跟踪的单词及最后认识 flag；可按 flag 过滤。"""
    _get_user_or_404(db, user_id)
    query = db.query(UserWordState).filter(UserWordState.user_id == user_id)
    if know_flag is not None:
        query = query.filter(UserWordState.know_flag == know_flag)
    return query.all()
