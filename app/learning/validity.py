"""判断一次跟读是否「有效」。

杂音、电视背景声、还没开口就停、念到一半被打断，这些都不该算学习结果：
既不该进学习记忆，也不该拉低均分、推进度。只有真的把这句（或这个词）念出来，
才让上层去评分、记录。
"""
import re

_TOKEN = re.compile(r"[a-z']+")

# 太短的功能词不参与覆盖率计算，否则 "a / the / is" 会虚高
_STOP = {
    "a", "an", "the", "is", "am", "are", "was", "were", "be", "been", "being",
    "do", "does", "did", "to", "of", "in", "on", "at", "for", "with", "and",
    "or", "but", "so", "if", "it", "its", "this", "that", "these", "those",
    "i", "you", "he", "she", "we", "they", "me", "him", "her", "us", "them",
    "my", "your", "his", "their", "our", "as", "by", "from", "not", "no",
    "oh", "ah", "um", "uh", "yeah", "ok", "okay",
}


def tokens(text: str) -> list[str]:
    return [t.replace("'", "") for t in _TOKEN.findall((text or "").lower())]


def coverage(target: str, heard: str) -> float:
    """heards 覆盖 target 内容词的比例（0~1）。"""
    want = {t for t in tokens(target) if t not in _STOP}
    if not want:
        want = set(tokens(target))
    if not want:
        return 1.0
    got = {t for t in tokens(heard) if t not in _STOP}
    return len(want & got) / len(want)


def judge(target: str, verdict: dict, study_ms: int = 0, voiced_ratio: float | None = None) -> dict | None:
    """返回 None 表示有效；否则返回 {reason, hint}。"""
    heard = (verdict.get("recognized_english") or "").strip()
    complete = bool(verdict.get("complete", True))

    if study_ms and study_ms < 600:
        return {"reason": "too_short", "hint": "才刚开始就停了，按住读完这一句再来"}
    if voiced_ratio is not None and voiced_ratio < 0.15:
        return {"reason": "noisy", "hint": "只听到杂音，靠近一点、大声读出来"}
    if not tokens(heard):
        return {"reason": "silent", "hint": "没听清英文，可能是背景声，再来一次"}

    cov = coverage(target, heard)
    if not complete and cov < 0.34:
        return {"reason": "noisy", "hint": "听到的内容和这句对不上，可能录到杂音，再来一次"}
    if not complete:
        return {"reason": "not_finished", "hint": "这句还没念完，我们再来一次"}
    return None


def judge_word(word: str, verdict: dict, study_ms: int = 0, voiced_ratio: float | None = None) -> dict | None:
    """单词更短，用包含关系判断有没有念到这个词。"""
    heard = (verdict.get("recognized_english") or "").strip().lower()
    if study_ms and study_ms < 350:
        return {"reason": "too_short", "hint": "没听到声音，再读一遍这个词"}
    if voiced_ratio is not None and voiced_ratio < 0.15:
        return {"reason": "noisy", "hint": "只听到杂音，靠近一点再读"}
    if not tokens(heard):
        return {"reason": "silent", "hint": "没听清，再说一遍这个词"}
    if not verdict.get("complete", True):
        return {"reason": "noisy", "hint": "听到的不是这个词，再读一遍"}
    return None
