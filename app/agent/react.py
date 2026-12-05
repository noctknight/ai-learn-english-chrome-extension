"""学习计划 ReAct Agent。

以 deepseek-v4-1-flash 为推理引擎，通过工具调用完成：
搜索影片 -> 下载/解析合法字幕 -> 分段读取候选句 -> 择优定稿计划。
每一轮记录 thought / action / observation，便于前端与调试回放。
"""
import json
from dataclasses import dataclass, field

from .. import llm
from ..config import settings
from ..subtitles import service as sub


@dataclass
class PlanAgentState:
    movie: dict | None = None
    timeline: list[dict] = field(default_factory=list)
    subtitle_path: str = ""
    selected: list[dict] = field(default_factory=list)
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
你的任务是：为一部电影挑选最适合"暂停跟读"的英文句子，形成学习计划。

工作流程（必须逐步执行）：
1. 调用 search_movie 找到目标影片的 tmdb_id。
2. 调用 load_subtitles 下载并解析字幕。
3. 用 read_lines 分页浏览候选句（至少浏览 3 页、覆盖影片前中后段）。
4. 挑选 {count} 句，调用 finalize_plan 提交。

选句标准：
- 5-14 个英文单词，句子完整、语法清晰；
- 口语化、高频表达、可迁移到日常对话；
- 内容适合儿童（避免暴力、成人、复杂讽刺）；
- 有中文字幕辅助理解；
- 尽量覆盖不同场景与句型，避免重复。

只输出工具调用，不要输出多余解释。"""


def _tool_search_movie(state: PlanAgentState, args: dict) -> dict:
    results = sub.search_titles(args["query"])
    if results and state.movie is None:
        state.movie = results[0]
    state.trace.append({"step": "search_movie", "query": args["query"], "found": len(results)})
    return {"results": results}


def _tool_load_subtitles(state: PlanAgentState, args: dict) -> dict:
    path, timeline = sub.fetch_timeline(
        int(args["tmdb_id"]), args.get("kind", "movie"), title_hint=str(args["tmdb_id"])
    )
    state.timeline = timeline
    state.subtitle_path = str(path)
    return {
        "cue_count": len(timeline),
        "with_english": sum(1 for c in timeline if c["english"]),
        "sample": timeline[:3],
    }


def _tool_read_lines(state: PlanAgentState, args: dict) -> dict:
    offset = int(args["offset"])
    limit = min(int(args["limit"]), 60)
    chunk = [c for c in state.timeline if c["english"]][offset: offset + limit]
    return {"offset": offset, "returned": len(chunk), "lines": chunk}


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
    "finalize_plan": _tool_finalize_plan,
}


def run_plan_agent(movie_query: str, *, count: int = 12, max_steps: int = 14) -> dict:
    """执行 ReAct 循环，返回选句计划与推理轨迹。"""
    state = PlanAgentState()
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT.format(count=count)},
        {"role": "user", "content": f"目标影片：{movie_query}，请生成 {count} 句跟读学习计划。"},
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
                "content": json.dumps(result, ensure_ascii=False)[:12000],
            })
            state.trace.append({"step": step, "action": fn, "args": args,
                                "observation": json.dumps(result, ensure_ascii=False)[:300]})

        if state.selected:
            break

    return {
        "selected": state.selected,
        "movie": state.movie,
        "subtitle_path": state.subtitle_path,
        "cue_count": len(state.timeline),
        "trace": state.trace,
    }
