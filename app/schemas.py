from datetime import datetime

from pydantic import BaseModel, Field

from .models import WordStatus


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


# ---------- API1：台词分析 ----------

class LineAnalysisRequest(BaseModel):
    line: str = Field("", description="当前电影台词，可为空")


class LineAnalysisResponse(BaseModel):
    words: list[dict]
    sentences: list[dict]


# ---------- API2：语音评估 ----------

class PartJudgement(BaseModel):
    score: int
    passed: bool
    feedback: str


class SpeechReviewResponse(BaseModel):
    recognized_english: str
    recognized_chinese: str
    pronunciation: PartJudgement
    meaning: PartJudgement
    correct_meaning: str
    overall_feedback: str
    # 中文释义错误时给出，base64 音频；正确时为 null
    correction_audio_base64: str | None = None
    correction_audio_format: str | None = None


# ---------- API3：对错归因 ----------

class TargetRecord(BaseModel):
    word: str
    correct: bool
    detail: str = Field("", description="可选的错误说明/反馈")


class LearningRecordRequest(BaseModel):
    source_line: str = ""
    targets: list[TargetRecord]


class RecordedState(BaseModel):
    word: str
    know_flag: bool
    status: WordStatus
    next_due_at: datetime | None


class LearningRecordResponse(BaseModel):
    recorded: int
    states: list[RecordedState]


# ---------- 统计 ----------

class StatsOut(BaseModel):
    total_words: int
    tracked_words: int
    known_words: int
    unknown_words: int
    mastered_words: int
    due_now: int
    average_recall_probability: float
