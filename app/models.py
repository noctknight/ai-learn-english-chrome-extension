import enum
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


class WordStatus(str, enum.Enum):
    NEW = "new"          # 从未复习
    LEARNING = "learning"
    REVIEW = "review"    # 已进入长期间隔
    MASTERED = "mastered"


class ReviewType(str, enum.Enum):
    PRONUNCIATION = "pronunciation"  # 跟读
    MEANING = "meaning"              # 含义理解


class Word(Base):
    __tablename__ = "words"

    id: Mapped[int] = mapped_column(primary_key=True)
    word: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    rank: Mapped[int] = mapped_column(Integer, unique=True, index=True)  # 词频排名，1=最高频
    phonetic: Mapped[str | None] = mapped_column(String(128), default="")
    pos: Mapped[str | None] = mapped_column(String(32), default="")      # 词性
    meaning: Mapped[str | None] = mapped_column(String(256), default="") # 中文释义

    states: Mapped[list["UserWordState"]] = relationship(back_populates="word")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    external_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    states: Mapped[list["UserWordState"]] = relationship(back_populates="user")


class UserWordState(Base):
    """每个用户对每个单词的记忆状态：最后是否认识的 flag + 时间 + SRS 调度字段。"""

    __tablename__ = "user_word_states"
    __table_args__ = (UniqueConstraint("user_id", "word_id", name="uq_user_word"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    word_id: Mapped[int] = mapped_column(ForeignKey("words.id"), index=True)

    know_flag: Mapped[bool] = mapped_column(Boolean, default=False)   # 最后一次复习是否认识
    last_review_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    review_count: Mapped[int] = mapped_column(Integer, default=0)
    correct_count: Mapped[int] = mapped_column(Integer, default=0)
    wrong_count: Mapped[int] = mapped_column(Integer, default=0)
    streak: Mapped[int] = mapped_column(Integer, default=0)           # 连续答对次数

    # SM-2 风格调度
    ease: Mapped[float] = mapped_column(Float, default=2.5)
    interval_seconds: Mapped[int] = mapped_column(Integer, default=0)
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    recall_probability: Mapped[float] = mapped_column(Float, default=1.0)  # 当前时刻的遗忘概率估计
    status: Mapped[WordStatus] = mapped_column(Enum(WordStatus), default=WordStatus.NEW)

    user: Mapped[User] = relationship(back_populates="states")
    word: Mapped[Word] = relationship(back_populates="states")


class ReviewLog(Base):
    __tablename__ = "review_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    word_id: Mapped[int] = mapped_column(ForeignKey("words.id"), index=True)
    review_type: Mapped[ReviewType] = mapped_column(Enum(ReviewType))

    target_text: Mapped[str] = mapped_column(String(512), default="")   # 目标台词/单词
    spoken_text: Mapped[str] = mapped_column(String(512), default="")   # 用户实际朗读（ASR 文本）
    user_answer: Mapped[str] = mapped_column(Text, default="")          # 用户对含义的解释/造句
    score: Mapped[int] = mapped_column(Integer, default=0)              # 0-100
    passed: Mapped[bool] = mapped_column(Boolean, default=False)
    know_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    judge_source: Mapped[str] = mapped_column(String(32), default="llm")  # llm / fallback
    feedback: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
