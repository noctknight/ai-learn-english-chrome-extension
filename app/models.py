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
    """学习者档案：一台机器上可以建多个（兄弟姐妹各一份），学习数据彼此隔离。"""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    external_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128), default="")          # 昵称，面板上显示
    age: Mapped[int | None] = mapped_column(Integer, nullable=True)
    english_level: Mapped[str] = mapped_column(String(16), default="beginner")  # starter/beginner/elementary/intermediate
    # 每天新学几句；空 = 按最近 14 天的实际速度自动算（周报里可改）
    new_per_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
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


# ---------- 影片学习计划 ----------

class LearningPlan(Base):
    """一部影片的学习计划，由 ReAct Agent 生成。"""

    __tablename__ = "learning_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(256), index=True)       # 影片名（匹配用）
    tmdb_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    subtitle_path: Mapped[str] = mapped_column(String(512), default="")
    age_group: Mapped[str] = mapped_column(String(32), default="kid")  # kid / adult
    status: Mapped[str] = mapped_column(String(32), default="ready")   # ready / learning / done
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    aliases: Mapped[str] = mapped_column(Text, default="[]")           # 片名别名 JSON（中英双语，供插件匹配）
    trace_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)

    items: Mapped[list["PlanItem"]] = relationship(back_populates="plan", cascade="all, delete-orphan")


class PlanItem(Base):
    """计划中的一句跟读表达。"""

    __tablename__ = "plan_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("learning_plans.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    start_ms: Mapped[int] = mapped_column(Integer, default=0)
    end_ms: Mapped[int] = mapped_column(Integer, default=0)
    english: Mapped[str] = mapped_column(String(512), default="")
    chinese: Mapped[str] = mapped_column(String(512), default="")
    focus_words: Mapped[str] = mapped_column(Text, default="[]")   # JSON: 重点词
    reason: Mapped[str] = mapped_column(String(512), default="")
    best_score: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    done: Mapped[bool] = mapped_column(Boolean, default=False)

    plan: Mapped[LearningPlan] = relationship(back_populates="items")


# ---------- 观看学习会话 ----------

class StudySession(Base):
    __tablename__ = "study_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("learning_plans.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="active")  # active / ended
    ma_session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # 方舟 Managed Agents 会话
    watched_ms: Mapped[int] = mapped_column(Integer, default=0)
    # 今天这一段看电影的时间窗（毫秒，影片时间轴）：只在这个区间里触发学习
    window_start_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    window_end_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_score: Mapped[int] = mapped_column(Integer, default=0)
    passed_items: Mapped[int] = mapped_column(Integer, default=0)


class StudyEvent(Base):
    """一次跟读尝试的事件（worker 异步落盘）。"""

    __tablename__ = "study_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("study_sessions.id"), index=True)
    plan_item_id: Mapped[int] = mapped_column(ForeignKey("plan_items.id"), index=True)
    action: Mapped[str] = mapped_column(String(32), default="read")  # pause / read / skip
    score: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[bool] = mapped_column(Boolean, default=False)
    study_ms: Mapped[int] = mapped_column(Integer, default=0)        # 本次学习耗时
    recognized_english: Mapped[str] = mapped_column(String(512), default="")
    feedback: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)


class SentenceBrief(Base):
    """句子学习要点缓存：难度分级、词汇、语法，按英文原文去重。"""

    __tablename__ = "sentence_briefs"

    id: Mapped[int] = mapped_column(primary_key=True)
    english: Mapped[str] = mapped_column(String(512), unique=True, index=True)
    chinese: Mapped[str] = mapped_column(String(512), default="")
    cefr: Mapped[str] = mapped_column(String(8), default="")          # A1/A2/B1/B2/C1
    ielts: Mapped[str] = mapped_column(String(16), default="")        # 雅思分数区间
    gre_words: Mapped[str] = mapped_column(Text, default="[]")        # GRE 级难词 JSON
    words_json: Mapped[str] = mapped_column(Text, default="[]")       # [{word,cefr,meaning}]
    grammar_json: Mapped[str] = mapped_column(Text, default="[]")     # [{point,explain}]
    literal: Mapped[str] = mapped_column(String(512), default="")      # 字面/常规译法（仅特殊用法时填）
    movie_note: Mapped[str] = mapped_column(String(512), default="")   # 电影语境里的实际意思
    version: Mapped[int] = mapped_column(Integer, default=0)           # 分析规则版本，升级后自动重算
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class LearningMemory(Base):
    """一次成功跟读的记忆：学到的句子、难度、词汇、语法、纠错要点与分数。"""

    __tablename__ = "learning_memories"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("learning_plans.id"), index=True)
    plan_item_id: Mapped[int] = mapped_column(ForeignKey("plan_items.id"), index=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("study_sessions.id"), index=True)
    english: Mapped[str] = mapped_column(String(512), default="")
    chinese: Mapped[str] = mapped_column(String(512), default="")
    cefr: Mapped[str] = mapped_column(String(8), default="")
    ielts: Mapped[str] = mapped_column(String(16), default="")
    gre_words: Mapped[str] = mapped_column(Text, default="[]")
    words_json: Mapped[str] = mapped_column(Text, default="[]")
    grammar_json: Mapped[str] = mapped_column(Text, default="[]")
    corrections_json: Mapped[str] = mapped_column(Text, default="[]")
    score: Mapped[int] = mapped_column(Integer, default=0)
    grade: Mapped[str] = mapped_column(String(16), default="")        # retry / pass / good / perfect
    passed: Mapped[bool] = mapped_column(Boolean, default=False)
    study_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)


class SentenceReview(Base):
    """句子级记忆状态（FSRS-lite）：每句台词一行，跨影片按归一化英文合并。

    跟读通过不再是终点：`due_at` 到点后这句会在下次打开同一部片时被标成「复习」。
    """

    __tablename__ = "sentence_reviews"
    __table_args__ = (UniqueConstraint("user_id", "english_norm", name="uq_user_sentence"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    english_norm: Mapped[str] = mapped_column(String(255), index=True)   # 归一化后的句子（匹配键）
    english: Mapped[str] = mapped_column(String(512), default="")        # 原始英文
    chinese: Mapped[str] = mapped_column(String(512), default="")
    movie: Mapped[str] = mapped_column(String(128), default="")          # 最近一次在哪部片学的
    plan_item_id: Mapped[int | None] = mapped_column(ForeignKey("plan_items.id"), nullable=True)

    stability: Mapped[float] = mapped_column(Float, default=0.4)         # 记忆稳定度（天）
    difficulty: Mapped[float] = mapped_column(Float, default=5.0)        # 难度（1–10）
    reps: Mapped[int] = mapped_column(Integer, default=0)
    lapses: Mapped[int] = mapped_column(Integer, default=0)
    last_score: Mapped[int] = mapped_column(Integer, default=0)
    last_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


class AlignmentRecord(Base):
    """字幕-音频校准结果：按「视频地址 + 识别模型」存一份，下次直接套用映射，不再重录重算。

    一条记录 = 一次成功的 ASR 对齐：
    - `video_url` / `video_key`：爱奇艺播放页地址（key 去掉 query/hash，作为唯一键）
    - `engine` / `model`：用的哪个引擎、哪个模型文件（如 whisper:tiny.en）
    - `base_srt` / `aligned_srt`：对齐前 / 对齐后的字幕，重算一律从 base 出发，避免二次叠加
    - `pieces_json`：分段仿射参数 [(lo, hi, slope, intercept), ...]，offset 就在这
    - `original_items_json`：对齐前 plan_items 的时间，用于「恢复原始时间轴」
    """

    __tablename__ = "alignment_records"
    __table_args__ = (UniqueConstraint("video_key", "model", name="uq_alignment_target"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("learning_plans.id"), nullable=True, index=True)
    video_url: Mapped[str] = mapped_column(String(1024), default="")
    video_key: Mapped[str] = mapped_column(String(512), default="", index=True)
    engine: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(128), default="")
    base_srt: Mapped[str] = mapped_column(String(512), default="")
    aligned_srt: Mapped[str] = mapped_column(String(512), default="")
    pieces_json: Mapped[str] = mapped_column(Text, default="[]")
    original_items_json: Mapped[str] = mapped_column(Text, default="[]")

    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    median_residual_ms: Mapped[int] = mapped_column(Integer, default=0)
    matched_tokens: Mapped[int] = mapped_column(Integer, default=0)
    segments: Mapped[int] = mapped_column(Integer, default=1)
    applied_count: Mapped[int] = mapped_column(Integer, default=0)      # 之后被复用了多少次

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
