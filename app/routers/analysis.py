import base64

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from .. import llm
from ..config import settings
from ..schemas import LineAnalysisRequest, LineAnalysisResponse, SpeechReviewResponse
from ..schemas import PartJudgement

router = APIRouter(tags=["learning"])


# ---------- API1 ----------

@router.post("/analysis/line", response_model=LineAnalysisResponse)
def analyze_line(payload: LineAnalysisRequest):
    """根据当前电影台词，切分最有学习价值的词汇和句子；台词可为空。"""
    try:
        return llm.analyze_line(payload.line)
    except llm.JudgeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# ---------- API2 ----------

@router.post("/learning/speech", response_model=SpeechReviewResponse)
async def review_speech(
    target_text: str = Form(...),
    audio: UploadFile = File(..., description="含英文复述+中文解释的录音"),
):
    """评估用户的英文复述与中文解释；中文释义错误时生成语音中文释义。"""
    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="音频内容为空")
    audio_format = (audio.filename or "").rsplit(".", 1)[-1].lower() or "wav"

    try:
        verdict = llm.evaluate_speech(target_text, audio_bytes, audio_format)
    except llm.JudgeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    correction_audio_base64 = None
    if not verdict["meaning"]["passed"] and verdict["correct_meaning"]:
        try:
            audio_out = llm.synthesize_speech(verdict["correct_meaning"])
            correction_audio_base64 = base64.b64encode(audio_out).decode("ascii")
        except llm.JudgeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    return SpeechReviewResponse(
        recognized_english=verdict["recognized_english"],
        recognized_chinese=verdict["recognized_chinese"],
        pronunciation=PartJudgement(**verdict["pronunciation"]),
        meaning=PartJudgement(**verdict["meaning"]),
        correct_meaning=verdict["correct_meaning"],
        overall_feedback=verdict["overall_feedback"],
        correction_audio_base64=correction_audio_base64,
        correction_audio_format=settings.tts_format if correction_audio_base64 else None,
    )
