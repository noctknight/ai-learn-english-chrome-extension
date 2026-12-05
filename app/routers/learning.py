"""学习画像与历史：插件面板展示"当前水平 / 今日进度 / 最近交互"。"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..database import get_db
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
