"""学习计划 ReAct Agent。

以 deepseek-v4-1-flash 为推理引擎，通过工具调用完成：
搜索影片 -> 下载/解析合法字幕 -> 分段读取候选句 -> 择优定稿计划。
每一轮记录 thought / action / observation，便于前端与调试回放。
"""
import json
import re
from dataclasses import dataclass, field

from .. import llm
from ..config import settings
from ..subtitles import service as sub
from ..subtitles.service import normalize_kind


@dataclass
class PlanAgentState:
    movie: dict | None = None
    word_range: tuple[int, int] = (5, 14)   # 目标句长，随学生水平收放
    timeline: list[dict] = field(default_factory=list)
    subtitle_path: str = ""
    selected: list[dict] = field(default_factory=list)
    english_only: bool = False
    video_duration_ms: int | None = None   # 当前画面的时长，用来挑时间轴对得上的字幕
    buckets: list[dict] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_movie",
            "description": "按片名（支持中文或英文）搜索影片，返回 tmdb_id、片名、年份等候选。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "片名"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "load_subtitles",
            "description": "为指定影片下载并解析合法字幕，得到带时间轴的中英句子列表。",
            "parameters": {
                "type": "object",
                "properties": {
                    "tmdb_id": {"type": "integer"},
                    "kind": {"type": "string", "enum": ["movie", "episode"], "default": "movie"},
                },
                "required": ["tmdb_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_lines",
            "description": "按偏移分页读取字幕句子，用于浏览候选。返回 index、时间轴、英文与中文。",
            "parameters": {
                "type": "object",
                "properties": {
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 60},
                },
                "required": ["offset", "limit"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scan_timeline",
            "description": (
                "按固定时间间隔扫描全片字幕，每个时间段返回一句最合适的跟读候选。"
                "用于“每 N 分钟一句”这类需要均匀覆盖整部影片的计划。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "interval_minutes": {
                        "type": "number",
                        "description": "相邻两句的间隔分钟数，默认 2",
                        "minimum": 0.5,
                        "maximum": 30,
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finalize_plan",
            "description": "提交最终学习计划。仅选择适合跟读的短句：5-14 个单词、语义完整、口语化、无生僻俚语、适合儿童理解。",
            "parameters": {
                "type": "object",
                "properties": {
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "index": {"type": "integer", "description": "字幕句子 index"},
                                "reason": {"type": "string", "description": "为什么选这句"},
                            },
                            "required": ["index"],
                        },
                    }
                },
                "required": ["items"],
            },
        },
    },
]

SYSTEM_PROMPT = """你是一个英语学习计划规划 Agent，服务对象是 5-10 岁儿童（及成人学习者）。
{student_hint}
你的任务是：为一部电影挑选最适合"暂停跟读"的英文句子，形成学习计划。

工作流程（必须逐步执行）：
1. 调用 search_movie 找到目标影片的 tmdb_id。
2. 调用 load_subtitles 下载并解析字幕。
3. 选择选句方式：
   - 若要求“按时间覆盖全片”（例如每 2 分钟一句，{interval_hint}）：调用 scan_timeline，它会按时间段各给一句候选；
     **每个时间段的候选都要保留**，只有出现脏话、暴力、成人内容或明显残缺听不懂的句子时才丢弃，
     保留数量应接近候选总数（通常 40-50 句）；按 index 全部提交 finalize_plan，
     reason 写成“第 X 分钟左右：选它的理由”。不要因为“觉得不够精彩”而删减。
   - 否则按目标句数挑选：用 read_lines 分页浏览候选句（至少浏览 3 页、覆盖影片前中后段），挑选 {count} 句提交。

选句标准：
- {word_lo}-{word_hi} 个英文单词（按学生当前水平），句子完整、语法清晰；
- 口语化、高频表达、可迁移到日常对话；
- 内容适合儿童（避免暴力、成人、复杂讽刺）；
- 有中文字幕辅助理解；
- 尽量覆盖不同场景与句型，避免重复。

只输出工具调用，不要输出多余解释。"""


# ---------- 时间轴分桶（按间隔均匀覆盖全片） ----------
_WORD_RE = re.compile(r"[A-Za-z']+")
_FILLER_RE = re.compile(
    r"^(oh|ah|hmm|hey|wow|okay|ok|yes|no|yeah|uh|um|hm+)[\s,.!?]*$", re.I
)
_RUDE_RE = re.compile(
    r"\b(dead|die|dies|kill|killed|murder|stupid|idiot|damn|hell|shit|fuck|sex)\b", re.I
)


def _score_line(cue: dict, word_range: tuple[int, int] = (5, 14)) -> int:
    """给一句台词的可跟读程度打分（越高越合适）；word_range 随学生水平变化。"""
    en = (cue.get("english") or "").strip()
    if not en:
        return -999
    words = _WORD_RE.findall(en)
    n = len(words)
    lo, hi = word_range
    score = 0
    if lo <= n <= hi:
        score += 40
    elif max(1, lo - 1) <= n <= hi + 4:
        score += 20
    else:
        score -= 25
    if en[-1] in ".!?":
        score += 10          # 句子完整
    if cue.get("chinese"):
        score += 10          # 有中文字幕
    if en[:1].isupper():
        score += 5
    if len(en) > 90:
        score -= 20
    if _FILLER_RE.match(en):
        score -= 60          # 纯语气词，学了没意义
    if en.endswith("...") or en.endswith("--"):
        score -= 15          # 被截断的半句
    if "♪" in en:
        score -= 30          # 歌词
    if _RUDE_RE.search(en):
        score -= 40          # 不适合儿童的内容
    return score


def bucket_candidates(
    timeline: list[dict],
    interval_ms: int,
    min_score: int = 10,
    word_range: tuple[int, int] = (5, 14),
    exclude_start_ms: set[int] | None = None,
) -> list[dict]:
    """把全片按时间切成等长窗口，每个窗口挑一句最优候选，保证均匀覆盖。

    word_range 控制目标句长（随学生水平调整），exclude_start_ms 用于跳过已学过的句子。
    """
    exclude = exclude_start_ms or set()
    buckets: dict[int, dict] = {}
    for cue in timeline:
        if not cue.get("english"):
            continue
        if cue["start_ms"] in exclude:
            continue
        score = _score_line(cue, word_range)
        if score < min_score:
            continue
        key = int(cue["start_ms"] // interval_ms)
        if key not in buckets or score > buckets[key]["score"]:
            buckets[key] = {**cue, "score": score, "bucket": key}

    # 相邻两句挨太近时只留分数高的，避免同一场景重复
    picked: list[dict] = []
    for key in sorted(buckets):
        cue = buckets[key]
        if picked and cue["start_ms"] - picked[-1]["start_ms"] < interval_ms * 0.55:
            if cue["score"] > picked[-1]["score"]:
                picked[-1] = cue
            continue
        picked.append(cue)
    return picked


def _tool_search_movie(state: PlanAgentState, args: dict) -> dict:
    results = sub.search_titles(args["query"])
    if results and state.movie is None:
        state.movie = results[0]
    state.trace.append({"step": "search_movie", "query": args["query"], "found": len(results)})
    return {"results": results}


def _tool_load_subtitles(state: PlanAgentState, args: dict) -> dict:
    base = state.movie if isinstance(state.movie, dict) else {}
    movie_name = base.get("name") or ""
    # 剧集别拿同名电影的 tmdb_id 顶替：老友记 第一季 和《老友记重聚特辑》是两部东西，
    # 时间轴对不上，会让孩子跟着错误的字幕念。
    if base and normalize_kind(base.get("kind")) == "tv" and normalize_kind(args.get("kind")) == "movie":
        if str(args.get("tmdb_id")) != str(base.get("tmdb_id")):
            return {"error": "搜到的是剧集，这个 tmdb_id 是同名电影，时间轴对不上；"
                             "请用同一部剧的 tmdb_id，拿不到中文字幕就如实说明"}

    tmdb_id = int(args["tmdb_id"])
    kind = args.get("kind", "movie")
    english_only = False
    try:
        path, timeline = sub.fetch_timeline(
            tmdb_id, kind, title_hint=str(tmdb_id), movie=movie_name or "",
        )
    except sub.SubtitleError as exc:
        # 没有中英对照就退一步用英文字幕，中文释义由后面的 translate 补
        got = sub.fetch_english_timeline(tmdb_id, kind, title_hint=str(tmdb_id),
                                         movie=movie_name or "",
                                         duration_ms=state.video_duration_ms)
        if not got:
            raise
        path, timeline = got
        english_only = True
        state.trace.append({"step": "english_only", "action": "fetch_english_timeline",
                            "observation": f"没有中英对照（{exc}），改用英文字幕"})
    state.timeline = timeline
    state.subtitle_path = str(path)
    state.english_only = english_only
    return {
        "cue_count": len(timeline),
        "with_english": sum(1 for c in timeline if c["english"]),
        "english_only": english_only,
        "note": "只有英文字幕，中文释义会在选句后由模型补" if english_only else "",
        "sample": timeline[:3],
    }


def _tool_read_lines(state: PlanAgentState, args: dict) -> dict:
    offset = int(args["offset"])
    limit = min(int(args["limit"]), 60)
    chunk = [c for c in state.timeline if c["english"]][offset: offset + limit]
    return {"offset": offset, "returned": len(chunk), "lines": chunk}


def _tool_scan_timeline(state: PlanAgentState, args: dict) -> dict:
    minutes = float(args.get("interval_minutes") or 2)
    picks = bucket_candidates(state.timeline, int(minutes * 60_000), word_range=state.word_range)
    state.buckets = picks
    duration = round(state.timeline[-1]["end_ms"] / 60_000, 1) if state.timeline else 0
    return {
        "interval_minutes": minutes,
        "duration_minutes": duration,
        "bucket_count": len(picks),
        "items": [
            {k: c[k] for k in ("index", "start_ms", "end_ms", "english", "chinese")}
            for c in picks
        ],
    }


def _tool_finalize_plan(state: PlanAgentState, args: dict) -> dict:
    by_index = {c["index"]: c for c in state.timeline}
    picked = []
    for item in args.get("items", []):
        src = by_index.get(int(item["index"]))
        if not src or not src["english"]:
            continue
        picked.append({
            "index": src["index"],
            "start_ms": src["start_ms"],
            "end_ms": src["end_ms"],
            "english": src["english"],
            "chinese": src["chinese"],
            "reason": item.get("reason", ""),
        })
    state.selected = picked
    return {"accepted": len(picked)}


_HANDLERS = {
    "search_movie": _tool_search_movie,
    "load_subtitles": _tool_load_subtitles,
    "read_lines": _tool_read_lines,
    "scan_timeline": _tool_scan_timeline,
    "finalize_plan": _tool_finalize_plan,
}


def _format_student(student: dict | None) -> tuple[str, int, int]:
    """把档案信息写成 prompt 里的学生段落，同时给出目标句长。"""
    if not student:
        return ("学生：未填档案，按 5-14 词的中性标准挑句。", 5, 14)
    lo, hi = (student.get("word_range") or [5, 14])[:2]
    age = f"{student['age']} 岁" if student.get("age") else "年龄未填"
    text = (
        f"学生：{student.get('name') or '小朋友'}，{age}，自评英语水平「{student.get('level_label')}」"
        f"（{student.get('level')}），目标句长 {lo}-{hi} 个英文单词。"
        "句子要让他念得下来、有成就感；宁可短一点、清楚一点，不要选长难句。"
    )
    return text, int(lo), int(hi)


def run_plan_agent(
    movie_query: str,
    *,
    count: int = 12,
    interval_minutes: float | None = None,
    max_steps: int = 16,
    student: dict | None = None,
    duration_ms: int | None = None,
) -> dict:
    """执行 ReAct 循环，返回选句计划与推理轨迹。

    interval_minutes 不为空时，按固定时间间隔覆盖全片（如每 2 分钟一句），
    句数由影片时长决定，count 只作为兜底提示。
    """
    student_hint, word_lo, word_hi = _format_student(student)
    state = PlanAgentState(word_range=(word_lo, word_hi), video_duration_ms=duration_ms)
    if interval_minutes:
        interval_hint = f"本次要求每 {interval_minutes:g} 分钟一句，覆盖全片"
        user_msg = (
            f"目标影片：{movie_query}，请生成覆盖全片、每 {interval_minutes:g} 分钟一句的跟读学习计划"
            "（先 search_movie、load_subtitles，再 scan_timeline）。"
        )
    else:
        interval_hint = "本次未指定间隔"
        user_msg = f"目标影片：{movie_query}，请生成 {count} 句跟读学习计划。"

    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT.format(
            count=count, interval_hint=interval_hint, student_hint=student_hint,
            word_lo=word_lo, word_hi=word_hi,
        )},
        {"role": "user", "content": user_msg},
    ]

    for step in range(max_steps):
        msg = llm.chat_messages(messages, tools=TOOLS, model=settings.chat_model, temperature=0.2)
        messages.append(msg)
        state.trace.append({"step": step, "thought": (msg.get("content") or "")[:500]})

        calls = msg.get("tool_calls") or []
        if not calls:
            break

        for call in calls:
            fn = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            handler = _HANDLERS.get(fn)
            if handler is None:
                result = {"error": f"未知工具 {fn}"}
            else:
                try:
                    result = handler(state, args)
                except Exception as exc:  # 工具失败要让模型看到并调整
                    result = {"error": str(exc)}
            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id", ""),
                "content": json.dumps(result, ensure_ascii=False)[:30000],
            })
            state.trace.append({"step": step, "action": fn, "args": args,
                                "observation": json.dumps(result, ensure_ascii=False)[:300]})

        if state.selected:
            break

    # 兜底：模型没能定稿时，直接用分桶结果，保证覆盖全片
    if not state.selected and state.buckets:
        state.selected = [
            {
                "index": c["index"],
                "start_ms": c["start_ms"],
                "end_ms": c["end_ms"],
                "english": c["english"],
                "chinese": c["chinese"],
                "reason": f"第 {c['start_ms'] // 60_000} 分钟：按间隔均匀覆盖",
            }
            for c in state.buckets
        ]
        state.trace.append({
            "step": "fallback",
            "action": "bucket_candidates",
            "observation": f"模型未定稿，使用分桶兜底 {len(state.selected)} 句",
        })

    # 英文字幕：成批翻译补中文，计划卡片才有中文可显示
    missing = [s for s in state.selected if not (s.get("chinese") or "").strip()]
    if missing:
        try:
            zh = llm.translate_lines([s["english"] for s in missing])
        except Exception:
            zh = {}
        filled = 0
        for s in missing:
            got = zh.get((s["english"] or "").strip())
            if got:
                s["chinese"] = got
                filled += 1
        state.trace.append({"step": "translate", "action": "translate_lines",
                            "observation": f"英文字幕补中文 {filled}/{len(missing)} 句"})

    return {
        "selected": state.selected,
        "movie": state.movie,
        "subtitle_path": state.subtitle_path,
        "cue_count": len(state.timeline),
        "trace": state.trace,
    }
