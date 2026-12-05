"""请求级依赖：当前学习者档案。

插件在每个请求上带 `X-Profile-Id`，后端据此把「计划 / 学习记录 / MA 会话」隔离到某一个人。
不带这个头（curl 调试、老版本插件）时按 user_id IS NULL 的老数据处理，等于“还没分档案”。
"""
from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from .database import get_db
from .models import User


def current_profile(
    x_profile_id: int | None = Header(None, alias="X-Profile-Id"),
    db: Session = Depends(get_db),
) -> User | None:
    if x_profile_id is None:
        return None
    user = db.get(User, x_profile_id)
    if not user:
        raise HTTPException(status_code=404, detail="档案不存在，请在插件设置里重新选一个")
    return user
