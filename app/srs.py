"""间隔重复 + 记忆衰减调度。

模型：
- 遗忘曲线回忆概率 R(t) = exp(-t / S)，t 为距上次复习的秒数，S 为记忆稳定度（秒）。
- 答对：SM-2 风格间隔递增（1 天 -> 3 天 -> 旧间隔 * ease），ease 小幅上升。
- 答错：重置为短间隔（10 分钟起，高频重练），ease 下降，复习队列中最高优先。
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from .models import UserWordState, WordStatus, Word

SECONDS = {
    "10min": 10 * 60,
    "30min": 30 * 60,
    "1day": 24 * 3600,
    "3day": 3 * 24 * 3600,
    "30day": 30 * 24 * 3600,
}

MIN_EASE = 1.3
MAX_EASE = 3.0


def recall_probability(state: UserWordState, now: datetime) -> float:
    """当前时刻的回忆概率估计；未复习过的新词视为 1.0（尚未安排）。"""
    if not state.last_review_at or state.interval_seconds <= 0:
        return 1.0
    elapsed = (now - state.last_review_at).total_seconds()
    if elapsed <= 0:
        return 1.0
    return max(0.0, min(1.0, pow(2.718281828, -elapsed / state.interval_seconds)))


def apply_review(state: UserWordState, passed: bool, now: datetime) -> UserWordState:
    """根据本次是否认识，更新记忆状态与下次复习时间。"""
    state.review_count += 1
    state.last_review_at = now
    state.know_flag = passed

    if not passed:
        state.wrong_count += 1
        state.streak = 0
        state.ease = max(MIN_EASE, state.ease - 0.2)
        state.status = WordStatus.LEARNING
        # 连续答错时短间隔退避：10min -> 20min -> 40min，封顶 1 天
        backoff = min(
            SECONDS["10min"] * (2 ** min(state.wrong_count - 1, 3)),
            SECONDS["1day"],
        )
        state.interval_seconds = backoff
        state.recall_probability = 0.5
    else:
        state.correct_count += 1
        state.streak += 1
        state.ease = min(MAX_EASE, state.ease + 0.05)

        if state.streak == 1:
            state.interval_seconds = SECONDS["1day"]
        elif state.streak == 2:
            state.interval_seconds = SECONDS["3day"]
        else:
            state.interval_seconds = int(state.interval_seconds * state.ease)

        if state.streak >= 5 and state.interval_seconds >= SECONDS["30day"]:
            state.status = WordStatus.MASTERED
        elif state.streak >= 2:
            state.status = WordStatus.REVIEW
        else:
            state.status = WordStatus.LEARNING
        state.recall_probability = 1.0

    state.due_at = now + timedelta(seconds=state.interval_seconds)
    return state


def _priority(state: UserWordState, now: datetime) -> tuple:
    """队列排序键，值越小越优先。

    不认识的 LEARNING 词最先，其次按逾期时长、累计错误次数，最后按词频排名。
    """
    overdue = (now - state.due_at).total_seconds() if state.due_at else 0.0
    tier = 0 if (state.status == WordStatus.LEARNING and not state.know_flag) else 1
    return (tier, -overdue, -state.wrong_count, state.word.rank)


def get_due_queue(db: Session, user_id: int, now: datetime, limit: int = 20) -> list[UserWordState]:
    # 惰性为新词创建状态，保证从未复习的高频词也能进入队列
    existing_word_ids = {
        row[0]
        for row in db.query(UserWordState.word_id).filter(UserWordState.user_id == user_id).all()
    }
    new_words = db.query(Word).filter(~Word.id.in_(existing_word_ids)).order_by(Word.rank).limit(limit).all()
    for w in new_words:
        db.add(UserWordState(user_id=user_id, word_id=w.id, due_at=now))
    if new_words:
        db.commit()

    due_states = (
        db.query(UserWordState)
        .filter(UserWordState.user_id == user_id, UserWordState.due_at <= now)
        .all()
    )
    due_states.sort(key=lambda s: _priority(s, now))
    return due_states[:limit]
