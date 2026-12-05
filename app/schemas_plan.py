"""学习计划与会话的请求/响应模型。"""
import json
from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class PlanGenerateRequest(BaseModel):
    movie: str = Field(..., description="影片名，支持中文或英文")
    count: int = Field(10, ge=3, le=120, description="计划句子数（未指定间隔时生效）")
    every_minutes: float | None = Field(
        None, ge=0.5, le=30,
        description="按固定时间间隔覆盖全片，如 2 表示每 2 分钟一句；设置后句数由影片时长决定",
    )
    age_group: str = Field("kid", description="kid / adult")
    user_id: int | None = None
    enrich: bool = Field(True, description="是否为每句生成重点词")


class PlanItemOut(BaseModel):
    id: int
    seq: int
    start_ms: int
    end_ms: int
    english: str
    chinese: str
    focus_words: list[dict] = []
    reason: str = ""
    best_score: int = 0
    attempts: int = 0
    done: bool = False

    model_config = {"from_attributes": True}

    @field_validator("focus_words", mode="before")
    @classmethod
    def parse_focus_words(cls, value):
        """ORM 里 focus_words 是 JSON 字符串，这里统一解析成列表。"""
        if isinstance(value, str):
            try:
                parsed = json.loads(value or "[]")
            except json.JSONDecodeError:
                return []
            return parsed if isinstance(parsed, list) else []
        return value


class PlanOut(BaseModel):
    id: int
    title: str
    tmdb_id: int | None
    age_group: str
    status: str
    item_count: int
    created_at: datetime
    items: list[PlanItemOut] = []

    model_config = {"from_attributes": True}


class PlanGenerateResponse(BaseModel):
    plan_id: int
    title: str
    item_count: int
    subtitle_path: str
    trace: list[dict] = []


class MatchOut(BaseModel):
    matched: bool
    plan_id: int | None = None
    title: str | None = None
    item_count: int | None = None


class ProfileOut(BaseModel):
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


class NextPlanOut(BaseModel):
    mode: str                     # resume（继续上次）/ new（按能力新建）/ exhausted（全学完）
    plan_id: int | None = None
    title: str
    item_count: int
    profile: ProfileOut
    note: str = ""
    resume_ms: int | None = None  # 上次学到哪（第一条没学完的句子起点），插件据此续播
    pending: int = 0              # 还有几句没学


class SessionStartIn(BaseModel):
    duration_minutes: int | None = None   # 家长设定的今天看多久（20~120 分钟），None = 不限
    start_ms: int | None = None           # 从影片哪个位置开始（续播），None = 第一条没学完的句子


class SessionStartOut(BaseModel):
    session_id: int
    plan_id: int
    title: str
    items: list[PlanItemOut]
    window_start_ms: int | None = None
    window_end_ms: int | None = None
    resume_item_id: int | None = None


class AttemptResult(BaseModel):
    plan_item_id: int
    session_id: int | None = None   # 原会话失效时后端自动补建，前端据此换绑
    complete: bool = True
    score: int
    grade: str = "pass"          # retry / pass / good / perfect
    passed: bool
    best_score: int
    done: bool
    recognized_english: str = ""
    recognized_chinese: str = ""
    accuracy: int = 0
    fluency: int = 0
    pronunciation: int = 0
    prosody: int = 0
    corrections: list[dict] = []
    level: dict = {}             # {cefr, ielts, gre_words}
    words: list[dict] = []
    grammar: list[dict] = []
    overall_feedback: str = ""
    next_action: str = ""        # drill_word / repeat_sentence / advance（MA 教练给的下一步）
    focus_word: str = ""         # 该回头补的单词
    invalid: bool = False        # 无效跟读（杂音/没念完/被打断）：不计分、不记录
    invalid_reason: str = ""     # too_short / noisy / silent / not_finished


class WordAttemptResult(BaseModel):
    word: str
    session_id: int | None = None
    complete: bool = True
    score: int
    grade: str = "retry"
    passed: bool
    recognized_english: str = ""
    accuracy: int = 0
    fluency: int = 0
    pronunciation: int = 0
    prosody: int = 0
    corrections: list[dict] = []
    overall_feedback: str = ""
    invalid: bool = False
    invalid_reason: str = ""


class SessionEndOut(BaseModel):
    session_id: int
    watched_ms: int
    total_score: int
    passed_items: int
    ended_at: datetime
