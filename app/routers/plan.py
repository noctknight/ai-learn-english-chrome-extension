"""学习计划：生成、查询、影片匹配。"""
import json
import re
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
        result = run_plan_agent(
            payload.movie, count=payload.count, interval_minutes=payload.every_minutes
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"计划生成失败：{exc}") from exc

    if not result["selected"]:
        raise HTTPException(status_code=422, detail="Agent 未能选出可用句子，请换个片名重试")

    movie = result.get("movie") or {}
    title = movie.get("name") or payload.movie
    aliases = list(dict.fromkeys([payload.movie.strip(), title]))  # 用户输入 + TMDB 名，中文名也能匹配

    plan = LearningPlan(
        user_id=payload.user_id,
        title=title,
        tmdb_id=movie.get("tmdb_id"),
        subtitle_path=result["subtitle_path"],
        age_group=payload.age_group,
        item_count=len(result["selected"]),
        aliases=json.dumps(aliases, ensure_ascii=False),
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


_PUNCT = re.compile(r"[\s\-_·:：,，.。!！?？'\"“”‘’()（）\[\]【】/|]+")


def _norm_title(text: str) -> str:
    """归一化片名：去掉空格标点、统一小写，避免“疯狂动物城-电影-高清”这类站点标题干扰。"""
    return _PUNCT.sub("", (text or "").lower())


def _match_score(plan: LearningPlan, query: str) -> int:
    names = [plan.title]
    try:
        names += json.loads(plan.aliases or "[]")
    except json.JSONDecodeError:
        pass
    best = 0
    for name in names:
        norm = _norm_title(name)
        if len(norm) < 2:
            continue
        if norm == query:
            return 1000
        if norm in query:          # 站点标题里包含计划片名，如 “疯狂动物城-电影-高清完整版”
            best = max(best, len(norm))
        elif len(query) >= 3 and query in norm:
            best = max(best, len(query))
    return best


@router.get("/match", response_model=MatchOut)
def match_plan(title: str, db: Session = Depends(get_db)):
    """按影片名匹配已有计划（Chrome 插件打开爱奇艺时调用，支持中英文与站点标题）。"""
    query = _norm_title(title)
    if not query:
        return MatchOut(matched=False)
    best_plan, best_score = None, 0
    for plan in db.query(LearningPlan).order_by(LearningPlan.id.desc()).all():
        score = _match_score(plan, query)
        if score > best_score:
            best_plan, best_score = plan, score
    if not best_plan:
        return MatchOut(matched=False)
    return MatchOut(
        matched=True, plan_id=best_plan.id, title=best_plan.title, item_count=best_plan.item_count
    )


@router.get("/{plan_id}", response_model=PlanOut)
def get_plan(plan_id: int, db: Session = Depends(get_db)):
    plan = db.get(LearningPlan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="计划不存在")
    data = PlanOut.model_validate(plan)
    data.items = [_to_out(i) for i in plan.items]
    return data
