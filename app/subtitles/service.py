"""字幕检索、下载与解析。

数据源：The Subtitle Database 公开 API（https://api.thesubtitledb.org），
仅用于语言学习与本地模拟，不提供任何影片视频内容。
"""
import re
from dataclasses import dataclass
from pathlib import Path

import httpx

from ..config import settings

CJK = re.compile(r"[\u4e00-\u9fff]")
EN_LINE = re.compile(r"^[A-Za-z0-9\s.,!?;:'\"\-–—()\[\]/&…]+$")
TIME_LINE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
)


class SubtitleError(RuntimeError):
    pass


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


def search_titles(query: str, limit: int = 8) -> list[dict]:
    """按片名搜索影片，返回 tmdb_id 等元信息。"""
    try:
        with _client() as c:
            resp = c.get("/app/search", params={"q": query})
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPError as exc:
        raise SubtitleError(f"字幕搜索失败：{exc}") from exc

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


def list_subtitles(tmdb_id: int, kind: str = "movie", limit: int = 100) -> list[SubtitleCandidate]:
    try:
        with _client() as c:
            resp = c.get(f"/app/titles/{kind}/{tmdb_id}/subtitles",
                         params={"sort": "newest", "limit": limit})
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


def fetch_timeline(tmdb_id: int, kind: str = "movie", title_hint: str = "subtitle") -> tuple[Path, list[dict]]:
    candidates = list_subtitles(tmdb_id, kind)
    if not candidates:
        raise SubtitleError("未找到可用 SRT 字幕")
    picked = pick_bilingual(candidates)
    path = download(picked, title_hint)
    return path, parse_srt(path)
