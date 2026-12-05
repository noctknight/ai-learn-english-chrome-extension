"""学习能力画像：从历史跟读记录推断学生当前水平，用于生成难度匹配的计划。"""
from dataclasses import asdict, dataclass
from datetime import timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import LearningPlan, PlanItem, StudyEvent, StudySession, User

LEVEL_LABELS = {
    "starter": "入门",
    "beginner": "初级",
    "elementary": "进阶",
    "intermediate": "熟练",
}

# 水平 -> (最小词数, 最大词数, 建议间隔分钟, 说明)
LEVELS: dict[str, tuple[int, int, float, str]] = {
    "starter": (3, 8, 3.0, "刚开始，先用最短的句子建立开口习惯"),
    "beginner": (4, 9, 2.5, "能跟读短句，重点练完整句子和常用表达"),
    "elementary": (5, 11, 2.0, "句子理解稳定，可以加长一点、加一点连读"),
    "intermediate": (7, 14, 1.5, "表达较流畅，可以挑战更长的句子和地道说法"),
}


@dataclass
class LearnerProfile:
    attempts: int
    passed: int
    pass_rate: float
    avg_score: float
    recent_avg: float
    trend: float
    avg_study_ms: int
    done_items: int
    review_items: int
    level: str
    level_label: str
    target_words: list[int]
    interval_minutes: float
    comment: str

    def to_dict(self) -> dict:
        return asdict(self)


def _level_label(level: str) -> str:
    return LEVEL_LABELS.get(level, "初级")


def build_profile(db: Session, user: User | None = None) -> LearnerProfile:
    """读取某个学习者（不传就是全部）的历史事件，估算水平并给出下一轮计划的选句参数。"""
    q = (
        db.query(StudyEvent)
        .join(StudySession, StudySession.id == StudyEvent.session_id)
        .filter(StudyEvent.action.notin_(["invalid", "incomplete"]))
    )
    if user is not None:
        q = q.filter(StudySession.user_id == user.id)
    events = q.order_by(StudyEvent.id.desc()).limit(300).all()
    attempts = len(events)
    passed = sum(1 for e in events if e.passed)
    scores = [e.score for e in events if e.score is not None]
    avg_score = round(sum(scores) / len(scores), 1) if scores else 0.0
    recent = [e.score for e in events[:20] if e.score is not None]
    recent_avg = round(sum(recent) / len(recent), 1) if recent else 0.0
    trend = round(recent_avg - avg_score, 1) if len(scores) >= 10 else 0.0
    study = [e.study_ms for e in events if e.study_ms]
    avg_study_ms = int(sum(study) / len(study)) if study else 0

    done_q = db.query(func.count(PlanItem.id)).join(LearningPlan, LearningPlan.id == PlanItem.plan_id)
    review_q = (
        db.query(func.count(PlanItem.id))
        .join(LearningPlan, LearningPlan.id == PlanItem.plan_id)
        .filter(PlanItem.attempts > 0, PlanItem.done.is_(False), PlanItem.best_score < 60)
    )
    if user is not None:
        done_q = done_q.filter(LearningPlan.user_id == user.id)
        review_q = review_q.filter(LearningPlan.user_id == user.id)
    done_items = done_q.filter(PlanItem.done.is_(True)).scalar() or 0
    review_items = review_q.scalar() or 0

    pass_rate = round(passed / attempts, 2) if attempts else 0.0

    if attempts == 0:
        level = "starter"
    elif attempts < 5:
        level = "beginner" if avg_score >= 40 else "starter"
    elif avg_score >= 85 and pass_rate >= 0.75 and attempts >= 15:
        level = "intermediate"
    elif avg_score >= 68 and pass_rate >= 0.45:
        level = "elementary"
    else:
        level = "beginner"

    # 明显进步就上调一档，持续下滑就下调一档
    order = ["starter", "beginner", "elementary", "intermediate"]
    idx = order.index(level)
    if trend >= 8 and idx < len(order) - 1:
        idx += 1
    elif trend <= -8 and idx > 0:
        idx -= 1
    level = order[idx]

    # 历史太少时，用档案里自评的水平起步；学几句之后自动改按实际表现校准
    seeded = bool(user is not None and user.english_level in LEVELS)
    if seeded and attempts < 5:
        level = user.english_level

    lo, hi, interval, comment = LEVELS[level]
    if attempts == 0:
        comment = (
            f"档案里选了「{_level_label(level)}」，先按 {lo}-{hi} 词起步，学几句后按实际表现自动校准。"
            if seeded else "还没有跟读记录，先从 3-8 词的最短句开始，建立开口习惯。"
        )

    return LearnerProfile(
        attempts=attempts,
        passed=passed,
        pass_rate=pass_rate,
        avg_score=avg_score,
        recent_avg=recent_avg,
        trend=trend,
        avg_study_ms=avg_study_ms,
        done_items=int(done_items),
        review_items=int(review_items),
        level=level,
        level_label=_level_label(level),
        target_words=[lo, hi],
        interval_minutes=interval,
        comment=comment,
    )


def today_stats(db: Session, user: User | None = None) -> dict:
    """今天的跟读句数与平均分，用于面板顶部。"""
    from datetime import date, datetime, time

    start = datetime.combine(date.today(), time.min)
    q = db.query(StudyEvent).join(StudySession, StudySession.id == StudyEvent.session_id)
    if user is not None:
        q = q.filter(StudySession.user_id == user.id)
    rows = q.filter(StudyEvent.created_at >= start).all()
    scores = [r.score for r in rows if r.score is not None]
    return {
        "count": len(rows),
        "avg_score": round(sum(scores) / len(scores)) if scores else 0,
        "passed": sum(1 for r in rows if r.passed),
    }


def recent_history(db: Session, plan_id: int | None = None, limit: int = 20,
                   user: User | None = None) -> list[dict]:
    """最近的学习交互，供插件面板展示。"""
    q = (
        db.query(StudyEvent, PlanItem)
        .join(PlanItem, PlanItem.id == StudyEvent.plan_item_id)
        .join(StudySession, StudySession.id == StudyEvent.session_id)
    )
    if plan_id:
        q = q.filter(StudySession.plan_id == plan_id)
    if user is not None:
        q = q.filter(StudySession.user_id == user.id)
    rows = q.order_by(StudyEvent.id.desc()).limit(min(limit, 50)).all()

    return [
        {
            "id": ev.id,
            # SQLite 里存的是 UTC，转成本机时区展示
            "at": (
                ev.created_at.replace(tzinfo=timezone.utc).astimezone().strftime("%m-%d %H:%M")
                if ev.created_at else ""
            ),
            "english": item.english,
            "chinese": item.chinese,
            "score": ev.score,
            "passed": ev.passed,
            "study_ms": ev.study_ms,
        }
        for ev, item in rows
    ]
