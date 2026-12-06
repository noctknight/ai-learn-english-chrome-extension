"""学习计划：生成、查询、影片匹配。"""
import json
import re
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import llm
from ..agent.react import run_plan_agent
from ..deps import current_profile
from ..learning import reviews
from ..learning.levels import get_brief
from ..learning.profile import LEVELS, build_profile
from ..database import get_db
from ..models import LearningPlan, PlanItem, User
from ..schemas_plan import (
    MatchOut, NextPlanOut, PlanGenerateRequest, PlanGenerateResponse, PlanItemOut, PlanOut,
)

router = APIRouter(prefix="/plans", tags=["plans"])


def _failure_reason(trace: list[dict]) -> str:
    """把 agent 踩到的真实原因捞出来给用户看，别只说「没选出句子」。"""
    import json as _json

    reasons: list[str] = []
    for step in trace or []:
        obs = step.get("observation")
        if isinstance(obs, str) and '"error"' in obs:
            try:
                detail = _json.loads(obs).get("error")
            except Exception:
                detail = None
            if detail and detail not in reasons:
                reasons.append(detail)
    if reasons:
        return "这部片的字幕没拿到：" + "；".join(reasons[:2]) + "。换部有中英对照的片，或把 SRT 放到 subtitles/ 目录"
    return "Agent 未能选出可用句子，请换个片名重试"


def _enrich(line: str) -> list[dict]:
    try:
        return llm.analyze_line(line)["words"]
    except llm.JudgeError:
        return []


def _student_hint(profile: User | None) -> dict | None:
    """把档案翻译成规划 Agent 能用的学生信息：昵称、年龄、自评水平、目标句长。"""
    if profile is None:
        return None
    level = profile.english_level if profile.english_level in LEVELS else "beginner"
    lo, hi, interval, _ = LEVELS[level]
    return {
        "name": profile.name or "小朋友",
        "age": profile.age,
        "level": level,
        "level_label": {"starter": "入门", "beginner": "初级",
                        "elementary": "进阶", "intermediate": "熟练"}[level],
        "word_range": [lo, hi],
        "interval_minutes": interval,
    }


@router.post("/generate", response_model=PlanGenerateResponse)
def generate_plan(payload: PlanGenerateRequest, db: Session = Depends(get_db),
                  profile: User | None = Depends(current_profile)):
    """由 ReAct Agent 自动搜片、下载合法字幕、选句并落库；选句会参考档案里的年龄与水平。"""
    try:
        result = run_plan_agent(
            payload.movie, count=payload.count, interval_minutes=payload.every_minutes,
            student=_student_hint(profile),
            duration_ms=(payload.duration_seconds or 0) * 1000 or None,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"计划生成失败：{exc}") from exc

    if not result["selected"]:
        raise HTTPException(status_code=422, detail=_failure_reason(result["trace"]))

    movie = result.get("movie") or {}
    title = movie.get("name") or payload.movie
    aliases = list(dict.fromkeys([payload.movie.strip(), title]))  # 用户输入 + TMDB 名，中文名也能匹配

    plan = LearningPlan(
        user_id=profile.id if profile else payload.user_id,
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
def list_plans(db: Session = Depends(get_db), profile: User | None = Depends(current_profile)):
    q = db.query(LearningPlan)
    q = q.filter(LearningPlan.user_id == profile.id) if profile else q.filter(
        LearningPlan.user_id.is_(None)
    )
    plans = q.order_by(LearningPlan.id.desc()).all()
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


def _best_plan(db: Session, title: str, user_id: int | None = None) -> LearningPlan | None:
    """只在当前档案（user_id=None 表示老数据）的计划里匹配，避免串到别人身上。"""
    query = _norm_title(title)
    if not query:
        return None
    q = db.query(LearningPlan)
    q = q.filter(LearningPlan.user_id == user_id) if user_id is not None else q.filter(
        LearningPlan.user_id.is_(None)
    )
    best_plan, best_score = None, 0
    for plan in q.order_by(LearningPlan.id.desc()).all():
        score = _match_score(plan, query)
        if score > best_score:
            best_plan, best_score = plan, score
    return best_plan


@router.get("/match", response_model=MatchOut)
def match_plan(title: str, db: Session = Depends(get_db),
               profile: User | None = Depends(current_profile)):
    """按影片名匹配已有计划（Chrome 插件打开爱奇艺时调用，支持中英文与站点标题）。"""
    plan = _best_plan(db, title, profile.id if profile else None)
    if not plan:
        return MatchOut(matched=False)
    return MatchOut(matched=True, plan_id=plan.id, title=plan.title, item_count=plan.item_count)


@router.get("/next", response_model=NextPlanOut)
def next_plan(title: str, force_new: bool = False, db: Session = Depends(get_db),
              profile_user: User | None = Depends(current_profile)):
    """打开影片时调用：读历史判断水平，未学完就续学，学完则按当前能力生成新计划。

    - resume：同一部片还有没学完的句子，直接接着学；
    - new：已学完（或 force_new），排除学过的句子，按画像的词长区间与间隔重新选句；
    - exhausted：全片可用句都学过了。
    """
    from pathlib import Path

    from ..agent.react import bucket_candidates
    from ..subtitles import service as sub

    profile = build_profile(db, profile_user)
    plan = _best_plan(db, title, profile_user.id if profile_user else None)
    if plan is None:
        raise HTTPException(status_code=404, detail="这部影片还没有学习计划，请先用 /plans/generate 生成")

    ordered = sorted(plan.items, key=lambda i: i.start_ms)
    due_map = reviews.due_item_map(db, plan.user_id, ordered)
    due_review = len(due_map)
    pending = [i for i in ordered if not i.done]
    if pending and not force_new:
        note = f"上次还剩 {len(pending)} 句没学完，接着来"
        if due_review:
            note += f"；另外有 {due_review} 句到期该复习了"
        return NextPlanOut(
            mode="resume", plan_id=plan.id, title=plan.title,
            item_count=plan.item_count, profile=profile.to_dict(),
            note=note, resume_ms=pending[0].start_ms, pending=len(pending),
            due_review=due_review, review_item_ids=sorted(due_map),
        )

    # 取时间轴（优先用已下载的字幕文件，避免重复下载）
    sub_path = Path(plan.subtitle_path) if plan.subtitle_path else None
    if sub_path and sub_path.exists():
        timeline = sub.parse_srt(sub_path)
    else:
        _, timeline = sub.fetch_timeline(
            plan.tmdb_id, "movie", title_hint=str(plan.tmdb_id), movie=plan.title
        )

    if not timeline:
        raise HTTPException(status_code=422, detail="字幕时间轴为空，无法生成计划")

    # 复习项：试过但没通过、最好成绩偏低的句子优先回炉
    review_src = [i for i in plan.items if i.attempts > 0 and not i.done and i.best_score < 60]
    review_src.sort(key=lambda i: i.best_score)
    review_quota = max(2, round(len(plan.items) * 0.15)) if plan.items else 2
    review_src = review_src[:review_quota]

    done_starts = {i.start_ms for i in plan.items if i.done}
    busy = done_starts | {i.start_ms for i in review_src}
    fresh = bucket_candidates(
        timeline,
        int(profile.interval_minutes * 60_000),
        word_range=tuple(profile.target_words),
        exclude_start_ms=busy,
    )

    if not fresh and not review_src:
        return NextPlanOut(
            mode="exhausted", plan_id=plan.id, title=plan.title,
            item_count=0, profile=profile.to_dict(),
            note="这部片可学的句子都学过了，换一部片，或者等复习到期再来",
            due_review=due_review, review_item_ids=sorted(due_map),
        )

    focus_by_english = {i.english: i.focus_words for i in plan.items}

    rows: list[dict] = []
    for item in review_src:
        rows.append({
            "start_ms": item.start_ms, "end_ms": item.end_ms,
            "english": item.english, "chinese": item.chinese,
            "focus_words": item.focus_words,
            "reason": f"复习：上次最高 {item.best_score} 分，再练一遍",
        })
    lo, hi = profile.target_words
    for cue in fresh:
        rows.append({
            "start_ms": cue["start_ms"], "end_ms": cue["end_ms"],
            "english": cue["english"], "chinese": cue["chinese"],
            "focus_words": focus_by_english.get(cue["english"], "[]"),
            "reason": f"第 {cue['start_ms'] // 60_000} 分钟 · 适配{profile.level_label}（目标 {lo}-{hi} 词）",
        })
    rows.sort(key=lambda r: r["start_ms"])

    # 复习项与新句可能撞在一起，按最小间隔去重（复习项优先）
    gap_min = int(profile.interval_minutes * 60_000 * 0.5)
    merged: list[dict] = []
    for row in rows:
        if merged and row["start_ms"] - merged[-1]["start_ms"] < gap_min:
            if merged[-1]["reason"].startswith("复习："):
                continue
            if row["reason"].startswith("复习："):
                merged[-1] = row
            continue
        merged.append(row)
    rows = merged

    new_plan = LearningPlan(
        user_id=plan.user_id, title=plan.title, tmdb_id=plan.tmdb_id,
        subtitle_path=plan.subtitle_path, age_group=plan.age_group,
        item_count=len(rows), aliases=plan.aliases,
        trace_json=json.dumps([{
            "step": "adaptive",
            "level": profile.level,
            "avg_score": profile.avg_score,
            "pass_rate": profile.pass_rate,
            "word_range": profile.target_words,
            "interval_minutes": profile.interval_minutes,
            "review": len(review_src),
            "fresh": len(fresh),
        }], ensure_ascii=False),
    )
    db.add(new_plan)
    db.flush()
    for seq, row in enumerate(rows, start=1):
        db.add(PlanItem(
            plan_id=new_plan.id, seq=seq, start_ms=row["start_ms"], end_ms=row["end_ms"],
            english=row["english"], chinese=row["chinese"],
            focus_words=row["focus_words"] if isinstance(row["focus_words"], str)
            else json.dumps(row["focus_words"], ensure_ascii=False),
            reason=row["reason"],
        ))
    db.commit()

    return NextPlanOut(
        mode="new", plan_id=new_plan.id, title=new_plan.title,
        item_count=new_plan.item_count, profile=profile.to_dict(),
        resume_ms=rows[0]["start_ms"] if rows else None, pending=new_plan.item_count,
        note=f"按{profile.level_label}水平新建 {new_plan.item_count} 句"
             + (f"，含 {len(review_src)} 句复习" if review_src else ""),
    )


@router.get("/items/{item_id}/brief")
def item_brief(item_id: int, db: Session = Depends(get_db)):
    """一句的学习要点：CEFR / 雅思难度、词汇、语法。有缓存就不再调模型。"""
    item = db.get(PlanItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="计划项不存在")
    return get_brief(db, item.english, item.chinese)


@router.get("/{plan_id}", response_model=PlanOut)
def get_plan(plan_id: int, db: Session = Depends(get_db)):
    plan = db.get(LearningPlan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="计划不存在")
    data = PlanOut.model_validate(plan)
    data.items = [_to_out(i) for i in plan.items]
    return data
