"""字幕检索 Agent（方舟 Managed Agents）。

主字幕源（The Subtitle Database）没有可用 SRT、或拿到的字幕不是中英对照时，
把片名交给一个专用 agent：它在公开字幕站点里找候选直链，返回 JSON。

边界：
- agent 只返回 URL，不传文件——下载、校验、解析都在本机完成，避免信任远程内容；
- 只接受 http(s) 直链，拒绝 localhost / 内网地址；
- 找不到就返回空数组，不编造 URL。
"""
import json
import re
from urllib.parse import urlparse

from ..agent import ma
from ..config import settings

MAX_CANDIDATES = 5
OK_SCHEMES = {"http", "https"}
BLOCKED_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "metadata"}

SYSTEM_PROMPT = """你是「字幕侦察员」。用户给你一部影片的名字（可能中英混写）、年份和 TMDB id，
你要在公开可访问的字幕站点里找到**中英双语 SRT** 的直链。

硬性规则：
1. 返回字幕文件的下载直链：.srt 最好，字幕站常见的 .zip / .srt.gz 下载链接也可以
   （后端会自动解压，只取里面的 .srt）。不要种子、磁力、网盘页面、整部影片资源包。
2. 不提供影片视频、不提供破解内容、不提供需要登录或付费的链接。
3. 最理想是一个文件里中英都有（lang=ze）。如果找不到这种，就同时给中文（zh）和英文（en）各至少 1 条
   同一版本的条目，后端会按时间轴合并成对照；只给中文或只给英文等于没用。
4. 无法确认的链接宁可不给；一条都找不到就返回空数组。不要编造 URL。
5. 最多 5 条候选，按可信度从高到低。
6. 至少翻 3 个站点的搜索结果页再决定放弃，建议顺序：subf2m.co → opensubtitles.com → subdl.com → yifysubtitles.ch。
   只有这些站点都确实没有可用直链时才返回空数组，不要打开第一个站就交白卷。
   站点返回 robots / 403 就换下一个，别硬刚。
7. 字幕详情页里的 download 按钮通常 302 到真实文件；把 302 之后的 location 当作候选 URL 返回即可，
   不必下载整个文件。subf2m 的下载链接会 302 到 isubcdn.com 的 .zip，这是可用的。
8. 跳过需要验证码/微信/登录的站点（如 subhd、opensubtitles.com 的网页搜索），别在它们身上花时间。
9. 全程不要复述过程、不要解说你在做什么，只输出最后那份 JSON。
10. 禁止起后台任务（task/长脚本循环），禁止写脚本批量抓几十个页面；整轮最多 6 条 bash 命令，
    必须在 90 秒内结束。抓不动就按已有信息给候选或返回空数组。

省时间的固定套路（照做，3~4 条命令就够）：
- 列表页：curl -s "https://subf2m.co/subtitles/searchbytitle?query=<片名英文>" 找到形如 /subtitles/<slug>/<语言码> 的详情页；
- 详情页里 grep -oE '/subtitles/[^"]+/[0-9]+/download' 拿到下载路径；
- 对每条候选跑 curl -sI -A "Mozilla/5.0" "https://subf2m.co<路径>"，取响应头 location 的完整 URL，
  那就是真正的文件地址（通常是 isubcdn.com 的 .zip）。
- 把这些 location URL 填进 JSON 就结束，不要再抓详情页正文。

只输出 JSON，不要解释文字：
{"candidates": [
  {"url": "https://example.com/xxx.srt", "lang": "ze", "confidence": 0.9,
   "reason": "中英双行，2023 年发布，与 2016 BluRay 版本匹配"}
]}
lang 取值：ze（中英双语）/ zh（中文）/ en（英文）。
"""


def enabled() -> bool:
    return bool(settings.subtitle_agent_id and (settings.agent_api_key or settings.llm_api_key))


def _json_blob(text: str) -> object | None:
    """从回复里抠出 JSON：先整体解析，再退到第一个 { 到最后一个 }。"""
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text).strip()
    for candidate in (text, text[text.find("{"): text.rfind("}") + 1] if "{" in text else ""):
        if not candidate:
            continue
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    return None


def _confidence(value) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.5
    return max(0.0, min(1.0, num))


def _safe_url(url: str) -> bool:
    try:
        p = urlparse(url)
    except ValueError:
        return False
    if p.scheme not in OK_SCHEMES or not p.netloc:
        return False
    host = (p.hostname or "").lower()
    if not host or host in BLOCKED_HOSTS or re.match(r"^(10|127|169\.254|192\.168)\.", host):
        return False
    return True


def extract_candidates(reply: str) -> list[dict]:
    """把 agent 回复解析成候选列表；所有不合规的项直接丢弃。"""
    blob = _json_blob(reply)
    if isinstance(blob, dict):
        items = blob.get("candidates") or []
    elif isinstance(blob, list):
        items = blob
    else:
        items = []

    out: list[dict] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url or url in seen or not _safe_url(url):
            continue
        seen.add(url)
        lang = str(item.get("lang") or "").lower()
        if lang not in {"ze", "zh", "zt", "en"}:
            lang = "zh"
        out.append({
            "url": url,
            "lang": lang,
            "confidence": _confidence(item.get("confidence")),
            "reason": str(item.get("reason") or "")[:120],
        })

    # 双语优先，其次按置信度
    out.sort(key=lambda c: (0 if c["lang"] in {"ze"} else 1, -c["confidence"]))
    return out[:MAX_CANDIDATES]


CACHE_TTL_SECONDS = 7 * 24 * 3600


def _cache_path():
    from pathlib import Path
    p = Path(settings.data_dir or "data") / "scout_cache.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _cache_get(key: str) -> list[dict] | None:
    import time
    try:
        blob = json.loads(_cache_path().read_text())
    except (OSError, json.JSONDecodeError):
        return None
    hit = blob.get(key)
    if not hit or time.time() - hit.get("ts", 0) > CACHE_TTL_SECONDS:
        return None
    return hit.get("candidates") or None


def _cache_put(key: str, candidates: list[dict]) -> None:
    import time
    try:
        blob = json.loads(_cache_path().read_text())
    except (OSError, json.JSONDecodeError):
        blob = {}
    blob[key] = {"ts": time.time(), "candidates": candidates}
    try:
        _cache_path().write_text(json.dumps(blob, ensure_ascii=False, indent=1))
    except OSError:
        pass


def find_candidates(movie: str, year: int | None = None, tmdb_id: int | None = None) -> list[dict]:
    """让 agent 找候选直链；未配置 agent 或调用失败都返回空列表（不抛异常）。"""
    if not enabled() or not movie:
        return []
    key = f"{tmdb_id or movie}"
    cached = _cache_get(key)
    if cached:
        return cached
    session_id = ma.create_session(
        title=f"subtitle:{movie}"[:60],
        agent_id=settings.subtitle_agent_id,
        env_id=settings.subtitle_agent_env_id or None,
    )
    ask = (
        f"影片：{movie}\n"
        f"年份：{year or '未知'}\n"
        f"TMDB：{tmdb_id or '未知'}\n"
        "请找中英双语 SRT 直链（找不到双语就给中文一条 + 英文一条）。"
    )
    try:
        reply = ma.turn(session_id, ask, timeout=settings.subtitle_agent_timeout_seconds)
    except Exception:                                  # 超时/网络问题都当作「没找到」
        return []
    candidates = extract_candidates(reply)
    if candidates:
        _cache_put(key, candidates)
    return candidates
