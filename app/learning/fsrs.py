"""句子级记忆调度（FSRS-lite，纯函数）。

单词有 `app/srs.py` 的 SM-2；这里管的是**整句台词**——孩子跟读通过一次不等于记住，
所以按「稳定度 S（天）+ 难度 D」排下次复习：

- 回忆概率 R(t) = exp(-t / S)，到期日 = 上次复习 + S 天（默认按 90% 保留率取整）。
- 第一次答对：S = 1 天；之后每答对一次按难度与评分放大（easy 涨得比 hard 快）。
- 答错：S 缩到 0.3 倍（最少 0.4 天，约 10 小时），难度上调，进明天的复习。

刻意保持纯函数 + 确定性（不依赖 now 之外的输入），方便单测，也方便以后换真正的 FSRS 参数。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

# 评分线（与 attempt 的通过线一致：score >= 60 算过）
PASS_SCORE = 60
MIN_STABILITY_DAYS = 0.4      # 约 10 小时
MAX_STABILITY_DAYS = 365.0

GRADES = ("again", "hard", "good", "easy")

_FIRST_STABILITY = {"again": 0.4, "hard": 0.8, "good": 1.0, "easy": 2.0}
_FIRST_DIFFICULTY = {"again": 7.0, "hard": 5.8, "good": 5.0, "easy": 4.2}
_GROWTH_BONUS = {"hard": 0.8, "good": 1.5, "easy": 2.1}
_DIFFICULTY_STEP = {"hard": 0.1, "good": 0.3, "easy": 0.5}
_LAPSE_RATIO = 0.3
_MAX_DIFFICULTY = 10.0
_MIN_DIFFICULTY = 1.0


@dataclass
class ReviewState:
    """一条句子的记忆状态。到期时间用 datetime，稳定度用「天」。"""

    stability: float = MIN_STABILITY_DAYS
    difficulty: float = 5.0
    reps: int = 0
    lapses: int = 0
    last_score: int = 0
    last_at: datetime | None = None
    due_at: datetime | None = None

    def to_dict(self) -> dict:
        return {
            "stability": self.stability,
            "difficulty": self.difficulty,
            "reps": self.reps,
            "lapses": self.lapses,
            "last_score": self.last_score,
            "last_at": self.last_at,
            "due_at": self.due_at,
        }


def grade_of(score: int) -> str:
    """把 0–100 的分数折成 FSRS 的四档评分。"""
    if score >= 90:
        return "easy"
    if score >= 75:
        return "good"
    if score >= PASS_SCORE:
        return "hard"
    return "again"


def review(state: ReviewState, score: int, now: datetime) -> ReviewState:
    """吃进一次跟读结果，返回新的记忆状态（不改原对象）。"""
    g = grade_of(score)
    reps = state.reps + 1

    if state.reps == 0:
        stability = _FIRST_STABILITY[g]
        difficulty = _FIRST_DIFFICULTY[g]
    elif g == "again":
        stability = max(MIN_STABILITY_DAYS, state.stability * _LAPSE_RATIO)
        difficulty = min(_MAX_DIFFICULTY, state.difficulty + 0.8)
    else:
        # 难度越低，同一档评分带来的间隔增长越快；easy 再乘一个加成
        ease = max(0.1, (_MAX_DIFFICULTY + 1 - state.difficulty) / _MAX_DIFFICULTY)
        growth = (1 + 0.8 * ease) * _GROWTH_BONUS[g]
        stability = min(MAX_STABILITY_DAYS, state.stability * growth)
        difficulty = max(_MIN_DIFFICULTY, state.difficulty - _DIFFICULTY_STEP[g])

    return ReviewState(
        stability=round(stability, 3),
        difficulty=round(difficulty, 2),
        reps=reps,
        lapses=state.lapses + (1 if g == "again" and state.reps > 0 else 0),
        last_score=int(score),
        last_at=now,
        due_at=now + timedelta(days=stability),
    )


def retention(state: ReviewState, now: datetime) -> float:
    """当前记忆保留率（0–1），面板上可以显示「这句快忘了」。"""
    if not state.last_at or state.stability <= 0:
        return 1.0
    elapsed_days = (now - state.last_at).total_seconds() / 86400
    if elapsed_days <= 0:
        return 1.0
    return round(min(1.0, max(0.0, 2.718281828 ** (-elapsed_days / state.stability))), 3)


_PUNCT = re.compile(r"[^0-9a-z']+")
_SPACES = re.compile(r"\s+")


def normalize(text: str) -> str:
    """句子归一化：小写、去标点、压空格。跨影片匹配同一句台词时用它做键。"""
    lowered = (text or "").lower().replace("’", "'").replace("‘", "'")
    return _SPACES.sub(" ", _PUNCT.sub(" ", lowered)).strip()


def bucket_due(due_ats: list[datetime | None], start: datetime, days: int = 7) -> list[int]:
    """把到期时间按天分桶（第 0 天 = start 当天，逾期全算进第 0 天）。"""
    buckets = [0] * max(1, days)
    for due in due_ats:
        if due is None:
            continue
        delta = (due.date() - start.date()).days
        idx = 0 if delta < 0 else delta
        if idx < len(buckets):
            buckets[idx] += 1
    return buckets
