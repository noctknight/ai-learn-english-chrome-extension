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


class MeaningSubmit(BaseModel):
    word_id: int
    user_answer: str = Field("", description="用户对含义的中文解释或英文造句")


class ReviewResult(BaseModel):
    log_id: int
    word_id: int
    score: int
    passed: bool
    know_flag: bool
    feedback: str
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
