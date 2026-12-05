"""学习画像与历史：插件面板展示"当前水平 / 今日进度 / 最近交互"。"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import LearningMemory
from ..learning.profile import build_profile, recent_history, today_stats
from ..schemas_plan import ProfileOut

router = APIRouter(prefix="/learning", tags=["learning"])


@router.get("/profile", response_model=ProfileOut)
def get_profile(db: Session = Depends(get_db)):
    """根据全部历史跟读记录推断当前水平与下一轮选句参数。"""
    return ProfileOut(**build_profile(db).to_dict())


@router.get("/today")
def get_today(db: Session = Depends(get_db)):
    return today_stats(db)


@router.get("/history")
def get_history(plan_id: int | None = None, limit: int = 20, db: Session = Depends(get_db)):
    return recent_history(db, plan_id, limit)


@router.get("/memories")
def list_memories(plan_id: int | None = None, limit: int = 20, db: Session = Depends(get_db)):
    """持久化的学习记忆：句子、难度、词汇、语法、纠错要点与分数。"""
    import json

    q = db.query(LearningMemory)
    if plan_id:
        q = q.filter(LearningMemory.plan_id == plan_id)
    rows = q.order_by(LearningMemory.id.desc()).limit(min(limit, 100)).all()

    def _load(raw: str) -> list:
        try:
            value = json.loads(raw or "[]")
            return value if isinstance(value, list) else []
        except json.JSONDecodeError:
            return []

    return [
        {
            "id": r.id, "english": r.english, "chinese": r.chinese,
            "cefr": r.cefr, "ielts": r.ielts,
            "gre_words": _load(r.gre_words), "words": _load(r.words_json),
            "grammar": _load(r.grammar_json), "corrections": _load(r.corrections_json),
            "score": r.score, "grade": r.grade, "passed": r.passed,
            "study_ms": r.study_ms,
        }
        for r in rows
    ]
