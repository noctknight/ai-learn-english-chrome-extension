"""字幕检索、下载与解析。

数据源：The Subtitle Database 公开 API（https://api.thesubtitledb.org），
仅用于语言学习与本地模拟，不提供任何影片视频内容。
"""
import bisect
import gzip
import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

import httpx

from ..config import settings
from . import scout

CJK = re.compile(r"[\u4e00-\u9fff]")
EN_LINE = re.compile(r"^[A-Za-z0-9\s.,!?;:'\"\-–—()\[\]/&…]+$")
TIME_LINE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
)


class SubtitleError(RuntimeError):
    pass


# 站点标题里的噪声：类型标签、画质、评分、年份、导航词，搜片前先剥掉
_NOISE = re.compile(
    r"(电视剧|电视连续剧|连续剧|剧集|综艺|动漫|动画|纪录片|电影|正片|预告|花絮|"
    r"高清|超清|蓝光|1080[Pp]|720[Pp]|4[Kk]|HDR|国语|粤语|中字|中文字幕|双语字幕|"
    r"在线观看|免费观看|速看|详情|豆瓣高分|豆瓣|更新至\S*|全\d+集)"
)
_YEAR = re.compile(r"[（(\[【]?\s*(19|20)\d{2}\s*[)）\]】]?")
_RATING = re.compile(r"\d+(\.\d+)?\s*分")
_SEASON = re.compile(r"第\s*[0-9一二三四五六七八九十]+\s*[季部]")
_EPISODE = re.compile(r"第\s*[0-9一二三四五六七八九十]+\s*集")
_SEP = re.compile(r"[\s\-_·•/|,，、]+")


def clean_title(query: str, drop_episode: bool = True) -> str:
    """把「老友记第一季-电视剧 1994/豆瓣高分」洗成能搜的「老友记」。

    站点标题里混着类型、年份、评分和导航文字，字幕源的搜索是按词匹配的，
    带这些后缀会直接 0 结果，所以先剥掉再搜；剧集名里的「第一季/第 3 集」也去掉。
    """
    text = (query or "").strip()
    if not text:
        return ""
    text = text.splitlines()[0]
    text = re.sub(r"[（(【\[].*?[)）】\]]", " ", text)
    text = _NOISE.sub(" ", text)
    text = _YEAR.sub(" ", text)
    text = _RATING.sub(" ", text)
    if drop_episode:
        text = _EPISODE.sub(" ", text)
        text = _SEASON.sub(" ", text)
    text = _SEP.sub(" ", text).strip()
    return text[:60]


def normalize_kind(kind: str | None) -> str:
    """字幕源的路径只认 movie / tv；搜索结果的 episode、series 都归到 tv。"""
    k = (kind or "movie").strip().lower()
    if k in {"episode", "episodes", "series", "tv", "tvshow", "tv_series", "show"}:
        return "tv"
    return "movie"


@dataclass
class SubtitleCandidate:
    id: int
    language: str
    release_name: str
    cues: int
    download_url: str


def _client() -> httpx.Client:
    return httpx.Client(base_url=settings.subtitle_api_base, timeout=30.0,
                        headers={"User-Agent": "ai-learn-english-chrome-extension/0.3"})


_EP_TOKEN = re.compile(r"(?:[Ss](\d{1,2})[Ee](\d{1,3})|(\d{1,2})[xX](\d{1,3}))")


def episode_token(name: str) -> str:
    """从发布名里抽 SxxEyy / NxNN，用来判断中英两条是不是同一集。"""
    m = _EP_TOKEN.search(name or "")
    if not m:
        return ""
    s_num = m.group(1) or m.group(3)
    e_num = m.group(2) or m.group(4)
    return f"S{int(s_num):02d}E{int(e_num):02d}"


def pick_single_pair(candidates: list[SubtitleCandidate],
                     same_episode: bool = False) -> tuple[SubtitleCandidate, SubtitleCandidate] | None:
    """主源没有双语文件时，挑一条中文 + 一条英文回去按时间轴合并。

    剧集必须同一集（SxxEyy 一致），否则字幕和画面根本对不上；电影不限制。
    """
    zh = [c for c in candidates if c.language in {"zh", "zt", "ze"}]
    en = [c for c in candidates if c.language == "en"]
    if not zh or not en:
        return None
    if not same_episode:
        return zh[0], en[0]
    by_token: dict[str, list[SubtitleCandidate]] = {}
    for c in en:
        token = episode_token(c.release_name)
        if token:
            by_token.setdefault(token, []).append(c)
    for z in zh:
        token = episode_token(z.release_name)
        if token and token in by_token:
            return z, by_token[token][0]
    return None


def search_titles(query: str, limit: int = 8) -> list[dict]:
    """按片名搜索影片，返回 tmdb_id 等元信息。

    逐级降级查询：原串 → 去噪声（年份 / 类型 / 评分）→ 再去季集。
    「老友记第一季-电视剧」直接搜是 0 条，但「老友记」有；不降级就等于找不到片子。
    """
    variants: list[str] = []
    for cand in (query, clean_title(query, drop_episode=False), clean_title(query)):
        c = (cand or "").strip()
        if c and c not in variants:
            variants.append(c)

    data = None
    last_exc: httpx.HTTPError | None = None
    for q in variants:
        try:
            with _client() as c:
                resp = c.get("/app/search", params={"q": q})
                resp.raise_for_status()
                got = resp.json()
        except httpx.HTTPError as exc:
            last_exc = exc
            continue
        if got.get("results"):
            data = got
            break
    if data is None:
        if last_exc is not None:
            raise SubtitleError(f"字幕搜索失败：{last_exc}") from last_exc
        return []

    out = []
    for r in data.get("results", [])[:limit]:
        out.append({
            "tmdb_id": r.get("tmdb_id"),
            "imdb": r.get("imdb"),
            "name": r.get("name"),
            "year": r.get("year"),
            "kind": r.get("kind"),
            "language_counts": r.get("language_counts", {}),
        })
    return out


def list_subtitles(tmdb_id: int, kind: str = "movie", limit: int = 100,
                   page: int = 1, language: str | None = None) -> list[SubtitleCandidate]:
    kind = normalize_kind(kind)
    params = {"sort": "newest", "limit": limit, "page": page}
    if language:
        params["lang"] = language          # 服务端的语言过滤，否则前几页全是挪威语
    try:
        with _client() as c:
            resp = c.get(f"/app/titles/{kind}/{tmdb_id}/subtitles", params=params)
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPError as exc:
        raise SubtitleError(f"字幕列表获取失败：{exc}") from exc

    items = []
    for s in data.get("subtitles", []):
        if (s.get("format") or "").lower() != "srt":
            continue
        items.append(SubtitleCandidate(
            id=s["id"],
            language=s.get("language", ""),
            release_name=s.get("release_name", ""),
            cues=s.get("cues", 0),
            download_url=s.get("download_url", ""),
        ))
    return items


def pick_bilingual(candidates: list[SubtitleCandidate]) -> SubtitleCandidate | None:
    """优先中英双语，其次中文，最后英文。"""
    for lang in ("ze", "zh", "zt"):
        for c in candidates:
            if c.language == lang:
                return c
    for c in candidates:
        if c.language == "en":
            return c
    return candidates[0] if candidates else None


def download(candidate: SubtitleCandidate, title_hint: str = "subtitle") -> Path:
    target_dir = Path(settings.subtitle_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w\-]+", "_", title_hint)[:60]
    path = target_dir / f"{safe}_{candidate.id}.srt"
    if path.exists() and path.stat().st_size > 0:
        return path

    try:
        with _client() as c:
            resp = c.get(f"/get/{candidate.id}", follow_redirects=True)
            resp.raise_for_status()
            content = resp.content
    except httpx.HTTPError as exc:
        raise SubtitleError(f"字幕下载失败：{exc}") from exc

    text = content.decode("utf-8-sig", errors="replace")
    if "-->" not in text:
        raise SubtitleError("下载内容不是有效 SRT")
    path.write_text(text, encoding="utf-8")
    return path


def _ms(h: str, m: str, s: str, ms: str) -> int:
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


def parse_srt(path: Path) -> list[dict]:
    """解析 SRT 为 [{index,start_ms,end_ms,english,chinese}]，中英自动分离。"""
    raw = Path(path).read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r"\r?\n\s*\r?\n", raw.strip())
    out: list[dict] = []

    for block in blocks:
        lines = [l.strip() for l in block.splitlines() if l.strip()]
        if len(lines) < 2:
            continue
        time_idx = next((i for i, l in enumerate(lines) if TIME_LINE.search(l)), None)
        if time_idx is None:
            continue
        m = TIME_LINE.search(lines[time_idx])
        start = _ms(*m.group(1, 2, 3, 4))
        end = _ms(*m.group(5, 6, 7, 8))

        zh_parts, en_parts = [], []
        for line in lines[time_idx + 1:]:
            cleaned = re.sub(r"<[^>]+>", "", line)
            cleaned = re.sub(r"\{\\[^}]*\}", "", cleaned).strip()
            if not cleaned:
                continue
            if CJK.search(cleaned):
                zh_parts.append(cleaned)
            elif EN_LINE.match(cleaned) and re.search(r"[A-Za-z]", cleaned):
                en_parts.append(cleaned)

        english = " ".join(en_parts).strip()
        chinese = " ".join(zh_parts).strip()
        if not english and not chinese:
            continue
        out.append({
            "index": len(out) + 1,
            "start_ms": start,
            "end_ms": end,
            "english": english,
            "chinese": chinese,
        })
    return out


def _looks_bilingual(cues: list[dict]) -> bool:
    """真正的中英对照：英文行和中文行都要有足够多，且量级像个正常字幕文件。"""
    if len(cues) < 20:
        return False
    need = max(10, len(cues) // 5)
    has_en = sum(1 for c in cues if c["english"]) >= need
    has_zh = sum(1 for c in cues if c["chinese"]) >= need
    return has_en and has_zh


def _fmt_ts(ms: int) -> str:
    h, rem = divmod(max(0, ms), 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms2 = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms2:03d}"


def merge_cues(zh_cues: list[dict], en_cues: list[dict], tol_ms: int = 1500) -> list[dict]:
    """把中文轨和英文轨按时间轴对齐成中英对照；对不上就返回空列表。

    用「双指针顺序匹配」：中英两条轨都按时间递增，逐条往后走，起始时间差在 tol_ms 内就配上。
    这样能容忍两条轨缺句子、整体偏移几十秒（不同发布版），也不至于张冠李戴。
    匹配率低于 50% 视为版本差异太大，返回空列表。
    """
    if len(zh_cues) < 20 or len(en_cues) < 20:
        return []
    zh_sorted = sorted(zh_cues, key=lambda c: c["start_ms"])
    en_sorted = sorted(en_cues, key=lambda c: c["start_ms"])

    merged: list[dict] = []
    hits = 0
    j = 0
    for cue in zh_sorted:
        while j < len(en_sorted) and en_sorted[j]["start_ms"] < cue["start_ms"] - tol_ms:
            j += 1
        english = ""
        if j < len(en_sorted) and abs(en_sorted[j]["start_ms"] - cue["start_ms"]) <= tol_ms:
            english = en_sorted[j]["english"]
            j += 1                                  # 配上了就把英文轨往前推，避免一条英文被反复用
        if english:
            hits += 1
        merged.append({
            "index": len(merged) + 1,
            "start_ms": cue["start_ms"],
            "end_ms": cue["end_ms"],
            "english": english,
            "chinese": cue["chinese"],
        })

    if hits < max(10, int(len(zh_sorted) * 0.5)):
        return []
    return merged


def write_srt(cues: list[dict], path: Path) -> Path:
    """把 cue 列表写成 SRT（英文在上、中文在下，插件按相邻两行分离）。"""
    lines = []
    for cue in cues:
        lines.append(str(cue["index"]))
        lines.append(f"{_fmt_ts(cue['start_ms'])} --> {_fmt_ts(cue['end_ms'])}")
        if cue.get("english"):
            lines.append(cue["english"])
        if cue.get("chinese"):
            lines.append(cue["chinese"])
        lines.append("")
    Path(path).write_text("\n".join(lines), encoding="utf-8")
    return Path(path)


MAX_DOWNLOAD_BYTES = 8 * 1024 * 1024
MAX_SRT_BYTES = 4 * 1024 * 1024


def _srt_from_zip(content: bytes) -> bytes:
    """从压缩包里取最大的 .srt；不碰视频、钥匙文件等其它成员。"""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            members = [
                info for info in zf.infolist()
                if info.filename.lower().endswith(".srt")
                and not info.is_dir()
                and info.file_size <= MAX_SRT_BYTES
            ]
            if not members:
                raise SubtitleError("压缩包里没有 .srt 文件")
            biggest = max(members, key=lambda i: i.file_size)
            return zf.read(biggest)
    except zipfile.BadZipFile as exc:
        raise SubtitleError(f"压缩包损坏：{exc}") from exc


def download_from_url(url: str, title_hint: str = "subtitle") -> Path:
    """下载 agent 给的直链：支持 .srt / .srt.gz / .zip（只取包里的 .srt），校验后落盘。"""
    target_dir = Path(settings.subtitle_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w\-]+", "_", title_hint or "subtitle")[:50]
    tail = re.sub(r"[^\w\-]+", "_", url.rsplit("/", 1)[-1])[:24] or "remote"
    path = target_dir / f"{safe}_{tail}.srt"
    if path.exists() and path.stat().st_size > 0:
        return path

    try:
        with httpx.Client(timeout=45.0, follow_redirects=True,
                          headers={"User-Agent": "ai-learn-english-chrome-extension/0.3"}) as c:
            resp = c.get(url)
            resp.raise_for_status()
            content = resp.content
    except httpx.HTTPError as exc:
        raise SubtitleError(f"字幕下载失败：{exc}") from exc

    if len(content) > MAX_DOWNLOAD_BYTES:
        raise SubtitleError("字幕文件过大，已放弃")

    if content[:2] == b"PK":
        content = _srt_from_zip(content)
    elif content[:2] == b"\x1f\x8b" or url.lower().endswith(".gz"):
        try:
            content = gzip.decompress(content)
        except OSError as exc:
            raise SubtitleError(f"字幕解压失败：{exc}") from exc

    text = content.decode("utf-8-sig", errors="replace")
    if "-->" not in text:
        text = content.decode("gb18030", errors="replace")   # 部分站点的中文 SRT 是 GBK
    if "-->" not in text:
        raise SubtitleError("下载内容不是有效 SRT")
    path.write_text(text, encoding="utf-8")
    return path


def _merge_from_api(tmdb_id: int, kind: str, title_hint: str,
                    reason: dict | None = None) -> tuple[Path, list[dict]] | None:
    """在主字幕源里翻几页，找中英各一条合成对照；剧集要求同一集。"""
    candidates: list[SubtitleCandidate] = []
    for page in (1, 2, 3):
        try:
            batch = list_subtitles(tmdb_id, kind, limit=100, page=page)
        except SubtitleError:
            break
        if not batch:
            break
        candidates.extend(batch)
        mains = pick_single_pair(candidates, same_episode=normalize_kind(kind) == "tv")
        if mains:
            zh_c, en_c = mains
            try:
                zh_path = download(zh_c, f"{title_hint}_zh")
                en_path = download(en_c, f"{title_hint}_en")
            except SubtitleError:
                continue
            merged = merge_cues(parse_srt(zh_path), parse_srt(en_path))
            if _looks_bilingual(merged):
                stem = re.sub(r"[^\w\-]+", "_", title_hint or str(tmdb_id))[:50]
                out = Path(settings.subtitle_dir) / (stem + "_merged.srt")
                write_srt(merged, out)
                return out, merged
    if reason is not None:
        has_zh = any(c.language in {"zh", "zt", "ze"} for c in candidates)
        has_en = any(c.language == "en" for c in candidates)
        if not has_zh:
            reason["why"] = "主字幕源里这部剧没有中文字幕（只有英文或其他语言）"
        elif not has_en:
            reason["why"] = "主字幕源里这部剧没有英文字幕"
        elif normalize_kind(kind) == "tv":
            reason["why"] = "主字幕源里中文和英文不是同一集，无法对齐"
    return None


def rank_english(candidates: list[SubtitleCandidate],
                 duration_ms: int | None = None) -> list[SubtitleCandidate]:
    """挑英文字幕：知道当前视频多长就按时长最接近排，否则按「带集号 + 句数适中」。

    字幕一条 cue 大约 2~3 秒，句数乘以 2.6 秒就是粗估时长——比「最新发布」靠谱得多：
    《老友记》里既有单集也有两集连播的合辑，选错就是整段错位。
    """
    def estimate(c: SubtitleCandidate) -> float:
        return c.cues * 2600

    def key(c: SubtitleCandidate) -> tuple:
        if duration_ms:
            delta = abs(estimate(c) - duration_ms) / max(duration_ms, 1)
            return (delta, 0 if episode_token(c.release_name) else 1)
        # 没时长：优先带集号的单片，句数落在单集区间（150~900）更可信
        single = 0 if 150 <= c.cues <= 900 else 1
        return (single, 0 if episode_token(c.release_name) else 1, -c.cues)

    return sorted(candidates, key=key)


def fetch_english_timeline(tmdb_id: int, kind: str, title_hint: str = "subtitle",
                          movie: str = "", duration_ms: int | None = None) -> tuple[Path, list[dict]] | None:
    """没有中英对照时退一步：只要英文字幕，中文释义交给模型补。

    剧集优先挑 release_name 里带集号的那条——整季打包的英文文件常常就是某一集，
    没有集号也能用，但时间轴未必对得上当前画面。
    """
    candidates: list[SubtitleCandidate] = []
    for page in (1, 2):
        try:
            batch = list_subtitles(tmdb_id, kind, limit=100, page=page, language="en")
        except SubtitleError:
            batch = []
        if not batch:
            break
        candidates.extend(batch)
        if len(candidates) >= 60:
            break

    en = rank_english([c for c in candidates if c.language == "en"], duration_ms)
    # 最多试 3 条：时长对得上的才用，全对不上就退回第一条（宁可用，也别整部片没字幕）
    for idx, cand in enumerate(en[:3]):
        try:
            path = download(cand, title_hint)
            cues = parse_srt(path)
        except SubtitleError:
            continue
        if not any(c.get("english") for c in cues):
            continue
        if duration_ms and cues:
            got = cues[-1]["end_ms"]
            if abs(got - duration_ms) > max(duration_ms * 0.08, 180_000) and idx < len(en[:3]) - 1:
                continue        # 时长明显对不上，换下一条
            # 字幕比视频长（如「S01E01-02 两集连播」的字幕配 22 分钟单集）：
            # 视频之后的部分剪掉，时间轴不动，只是别再往后扫、别选出还没演到的句子。
            cues = [c for c in cues if c["start_ms"] <= duration_ms + 5_000] or cues
        return path, cues

    if scout.enabled():
        try:
            for cand in scout.find_candidates(movie or title_hint, tmdb_id=tmdb_id):
                if cand.get("lang") not in {"en"}:
                    continue
                try:
                    path = download_from_url(cand["url"], title_hint)
                except SubtitleError:
                    continue
                cues = parse_srt(path)
                if any(c.get("english") for c in cues):
                    return path, cues
        except Exception:
            return None
    return None


def fetch_timeline(tmdb_id: int, kind: str = "movie", title_hint: str = "subtitle",
                   movie: str = "") -> tuple[Path, list[dict]]:
    """先走主字幕源；拿不到中英对照时，交给字幕 Agent 找候选直链再下载。"""
    api_error: SubtitleError | None = None
    if tmdb_id:
        try:
            candidates = list_subtitles(tmdb_id, kind)
            picked = pick_bilingual(candidates)
            if not picked:
                api_error = SubtitleError("主字幕源没有可用 SRT")
            else:
                path = download(picked, title_hint)
                cues = parse_srt(path)
                if _looks_bilingual(cues):
                    return path, cues
                api_error = SubtitleError("主字幕源的字幕没有中英文对照")
        except SubtitleError as exc:
            api_error = exc

        # 主源经常是「中文一条、英文一条」而不是双语文件：同集配对后按时间轴合并
        if api_error is not None:
            why: dict = {}
            try:
                merged = _merge_from_api(tmdb_id, kind, title_hint, why)
            except Exception:
                merged = None
            if merged:
                return merged
            if why.get("why"):
                api_error = SubtitleError(why["why"])

    last_error: SubtitleError = api_error or SubtitleError("未找到可用字幕")
    name = movie or title_hint
    if scout.enabled():
        zh_file: Path | None = None
        en_file: Path | None = None
        try:
            for cand in scout.find_candidates(name, tmdb_id=tmdb_id):
                try:
                    path = download_from_url(cand["url"], title_hint or name)
                except SubtitleError as exc:
                    last_error = exc
                    continue
                cues = parse_srt(path)
                if _looks_bilingual(cues):
                    return path, cues
                # 单语文件先存着：中英各一份还能按时间轴合并
                if cand.get("lang") in {"en"} and not en_file:
                    en_file = path
                elif cand.get("lang") in {"zh", "zt", "ze"} and not zh_file:
                    zh_file = path
                last_error = SubtitleError("Agent 给的字幕没有中英文对照")
        except Exception as exc:                      # agent 超时/报错都不能让生成计划整体失败
            last_error = SubtitleError(f"字幕 Agent 不可用：{exc}")

        if zh_file and en_file:
            merged = merge_cues(parse_srt(zh_file), parse_srt(en_file))
            if _looks_bilingual(merged):
                stem = re.sub(r"[^\w\-]+", "_", title_hint or name)[:50]
                out = Path(settings.subtitle_dir) / (stem + "_merged.srt")
                write_srt(merged, out)
                return out, merged
            last_error = SubtitleError("中英字幕版本对不上，无法合并")

    # 把两段原因都说清楚：主源是「没有双语」还是「没有中文」，字幕 Agent 又补了什么
    if api_error and last_error and str(last_error) != str(api_error):
        raise SubtitleError(f"{api_error}；{last_error}")
    raise SubtitleError(str(last_error))
