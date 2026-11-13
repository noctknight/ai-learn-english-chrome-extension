from datetime import datetime

from pydantic import BaseModel, Field

from .models import ReviewType, WordStatus


class UserCreate(BaseModel):
    external_id: str = Field(..., max_length=128, description="外部系统用户标识")
    name: str = Field("", max_length=128)


class UserOut(BaseModel):
    id: int
    external_id: str
    name: str
    created_at: datetime

    model_config = {"from_attributes": True}


class WordOut(BaseModel):
    id: int
    word: str
    rank: int
    phonetic: str | None
    pos: str | None
    meaning: str | None

    model_config = {"from_attributes": True}


class StateOut(BaseModel):
    id: int
    word_id: int
    know_flag: bool
    last_review_at: datetime | None
    review_count: int
    correct_count: int
    wrong_count: int
    streak: int
    interval_seconds: int
    due_at: datetime | None
    recall_probability: float
    status: WordStatus
    word: WordOut

    model_config = {"from_attributes": True}


class PartJudgement(BaseModel):
    score: int
    passed: bool
    feedback: str


class ReviewResult(BaseModel):
    log_ids: list[int]
    word_id: int
    recognized_english: str
    recognized_chinese: str
    pronunciation: PartJudgement
    meaning: PartJudgement
    overall_passed: bool
    know_flag: bool
    overall_feedback: str
    next_due_at: datetime | None
    status: WordStatus


class StatsOut(BaseModel):
    total_words: int
    tracked_words: int
    known_words: int
    unknown_words: int
    mastered_words: int
    due_now: int
    average_recall_probability: float
