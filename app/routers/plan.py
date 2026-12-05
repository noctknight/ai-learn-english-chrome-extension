"""学习计划：生成、查询、影片匹配。"""
import json
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import llm
from ..agent.react import run_plan_agent
from ..database import get_db
from ..models import LearningPlan, PlanItem
from ..schemas_plan import MatchOut, PlanGenerateRequest, PlanGenerateResponse, PlanItemOut, PlanOut

router = APIRouter(prefix="/plans", tags=["plans"])


def _enrich(line: str) -> list[dict]:
    try:
        return llm.analyze_line(line)["words"]
    except llm.JudgeError:
        return []


@router.post("/generate", response_model=PlanGenerateResponse)
def generate_plan(payload: PlanGenerateRequest, db: Session = Depends(get_db)):
    """由 ReAct Agent 自动搜片、下载合法字幕、选句并落库。"""
    try:
        result = run_plan_agent(payload.movie, count=payload.count)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"计划生成失败：{exc}") from exc

    if not result["selected"]:
        raise HTTPException(status_code=422, detail="Agent 未能选出可用句子，请换个片名重试")

    movie = result.get("movie") or {}
    title = movie.get("name") or payload.movie

    plan = LearningPlan(
        user_id=payload.user_id,
        title=title,
        tmdb_id=movie.get("tmdb_id"),
        subtitle_path=result["subtitle_path"],
        age_group=payload.age_group,
        item_count=len(result["selected"]),
        trace_json=json.dumps(result["trace"], ensure_ascii=False),
    )
    db.add(plan)
    db.flush()

    focus_map: dict[str, list[dict]] = {}
    if payload.enrich:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for line, words in zip(
                [s["english"] for s in result["selected"]],
                pool.map(_enrich, [s["english"] for s in result["selected"]]),
            ):
                focus_map[line] = words

    for seq, item in enumerate(result["selected"], start=1):
        db.add(PlanItem(
            plan_id=plan.id,
            seq=seq,
            start_ms=item["start_ms"],
            end_ms=item["end_ms"],
            english=item["english"],
            chinese=item["chinese"],
            focus_words=json.dumps(focus_map.get(item["english"], []), ensure_ascii=False),
            reason=item.get("reason", ""),
        ))
    db.commit()

    return PlanGenerateResponse(
        plan_id=plan.id,
        title=title,
        item_count=plan.item_count,
        subtitle_path=plan.subtitle_path,
        trace=result["trace"],
    )


def _to_out(item: PlanItem) -> PlanItemOut:
    return PlanItemOut(
        id=item.id, seq=item.seq, start_ms=item.start_ms, end_ms=item.end_ms,
        english=item.english, chinese=item.chinese,
        focus_words=json.loads(item.focus_words or "[]"),
        reason=item.reason, best_score=item.best_score,
        attempts=item.attempts, done=item.done,
    )


@router.get("", response_model=list[PlanOut])
def list_plans(db: Session = Depends(get_db)):
    plans = db.query(LearningPlan).order_by(LearningPlan.id.desc()).all()
    out = []
    for p in plans:
        item = PlanOut.model_validate(p)
        item.items = [_to_out(i) for i in p.items]
        out.append(item)
    return out


@router.get("/match", response_model=MatchOut)
def match_plan(title: str, db: Session = Depends(get_db)):
    """按影片名匹配已有计划（Chrome 插件打开爱奇艺时调用）。"""
    plan = (
        db.query(LearningPlan)
        .filter(LearningPlan.title.contains(title))
        .order_by(LearningPlan.id.desc())
        .first()
    )
    if not plan:
        return MatchOut(matched=False)
    return MatchOut(matched=True, plan_id=plan.id, title=plan.title, item_count=plan.item_count)


@router.get("/{plan_id}", response_model=PlanOut)
def get_plan(plan_id: int, db: Session = Depends(get_db)):
    plan = db.get(LearningPlan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="计划不存在")
    data = PlanOut.model_validate(plan)
    data.items = [_to_out(i) for i in plan.items]
    return data
