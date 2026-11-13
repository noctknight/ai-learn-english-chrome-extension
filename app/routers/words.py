from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Word
from ..schemas import WordOut

router = APIRouter(prefix="/words", tags=["words"])


@router.get("", response_model=list[WordOut])
def list_words(skip: int = 0, limit: int = 100, db: Session = Depends(get_db)):
    """按常见度排名（rank 升序）分页返回词表。"""
    return db.query(Word).order_by(Word.rank).offset(skip).limit(limit).all()


@router.get("/{word_id}", response_model=WordOut)
def get_word(word_id: int, db: Session = Depends(get_db)):
    word = db.get(Word, word_id)
    if not word:
        raise HTTPException(status_code=404, detail="单词不存在")
    return word
