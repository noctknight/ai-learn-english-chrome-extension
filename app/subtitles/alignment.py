"""字幕-音频对齐引擎。

输入：SRT cue 列表（带英文文本与原始时间轴）和 ASR 词级时间戳（真实画面时间）。
输出：按真实时间重写过的 cue 列表，以及置信度 / 拟合参数。

思路：
1. 两侧文本都归一化成 token（小写、去标点、丢语气词）；
2. 带状 Needleman-Wunsch 做 token 序列对齐（时间轴单调，不需要全矩阵），
   匹配上的 token 形成「字幕时间 ↔ 真实时间」锚点；
3. 最小二乘拟合仿射映射，残差大的锚点用 RANSAC 思路剔除；
4. 整体残差仍大说明中间有剪辑跳变，按残差断点分段拟合（最多 3 段）；
5. 按映射重写每条 cue 的时间戳。匹配率过低 = 字幕根本不是这一集，拒绝改写。
"""
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from statistics import median

from .asr import ASRWord

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_FILLERS = {"um", "uh", "uhh", "umm", "hmm", "mm", "mmm", "er", "ah", "erm", "huh", "huh-uh"}

# 对齐状态码：1=对角线（匹配/不匹配都走这），2=上方（SRT 侧 gap），3=左方（ASR 侧 gap）
_DIAG, _UP, _LEFT = 1, 2, 3
_NEG = -10**9


def tokenize(text: str, *, drop_fillers: bool = True) -> list[str]:
    tokens = _TOKEN_RE.findall((text or "").lower())
    if drop_fillers:
        return [t for t in tokens if t not in _FILLERS]
    return tokens


def transcript_similarity(text_a: str, text_b: str) -> float:
    """两段文本归一化后的相似度（0~1），用于判断字幕是不是当前这一集。"""
    a = " ".join(tokenize(text_a))
    b = " ".join(tokenize(text_b))
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


# (token, token_start_ms, token_end_ms, cue_index)
SrtToken = tuple[str, int, int, int]
# (token, word_start_ms, word_end_ms)
AsrToken = tuple[str, int, int]


def _build_srt_tokens(cues: list[dict]) -> list[SrtToken]:
    out: list[SrtToken] = []
    for cue in cues:
        toks = tokenize(cue.get("english", ""))
        span = int(cue["end_ms"]) - int(cue["start_ms"])
        for k, tok in enumerate(toks):
            s = int(cue["start_ms"]) + round(k * span / len(toks))
            e = int(cue["start_ms"]) + round((k + 1) * span / len(toks))
            out.append((tok, s, e, int(cue["index"])))
    return out


def _build_asr_tokens(words: list[ASRWord]) -> list[AsrToken]:
    out: list[AsrToken] = []
    for w in words:
        for tok in tokenize(w.text):
            out.append((tok, w.start_ms, w.end_ms))
    return out


def _sequence_align(a: list[SrtToken], b: list[AsrToken]) -> list[tuple[float, float]]:
    """带状 NW 对齐，返回锚点 [(srt_mid_ms, real_mid_ms)]。"""
    n, m = len(a), len(b)
    if not n or not m:
        return []
    band = max(40, min(n, m) // 15)

    prev = [_NEG] * (m + 1)
    prev[0] = 0
    pointer_rows: list[dict[int, int]] = []

    for i in range(1, n + 1):
        cur = [_NEG] * (m + 1)
        row: dict[int, int] = {}
        # 窗口要同时容得下两种假设：等长时沿主对角线 1:1；
        # 只录到前几分钟时，前 1:1 对齐、之后全是 SRT 侧 gap，
        # 所以下界按长度比例收、上界放开到 i，不能把窗口整体压斜
        lo = max(1, int(i * m / n) - band)
        hi = min(m, i + band)
        ai = a[i - 1][0]
        for j in range(lo, hi + 1):
            best, code = _NEG, 0
            diag = prev[j - 1]
            if diag > _NEG:
                # 主对角线小偏置：重复词很多时，「把 90 个 ASR 词摊到 360 个位置」
                # 也能凑出一堆匹配，和正确的 1:1 路径同分；按离主对角线的距离轻微
                # 扣分（真实 4% 漂移只扣零点几分，错误摊分一路扣到几十分）
                diag += (1 if ai == b[j - 1][0] else -1) - 0.01 * abs(i - j)
                if diag > best:
                    best, code = diag, _DIAG
            up = prev[j]
            if up > _NEG:
                up -= 1
                if up > best:
                    best, code = up, _UP
            left = cur[j - 1]
            if left > _NEG:
                left -= 1
                if left > best:
                    best, code = left, _LEFT
            cur[j] = best
            row[j] = code
        pointer_rows.append(row)
        prev = cur

    end_j = max(range(m + 1), key=lambda j: prev[j])
    anchors: list[tuple[float, float]] = []
    i, j = n, end_j
    while i > 0 and j > 0:
        code = pointer_rows[i - 1].get(j)
        if code == _DIAG:
            sa, sb = a[i - 1], b[j - 1]
            if sa[0] == sb[0]:
                anchors.append(((sa[1] + sa[2]) / 2.0, (sb[1] + sb[2]) / 2.0))
            i -= 1
            j -= 1
        elif code == _UP:
            i -= 1
        elif code == _LEFT:
            j -= 1
        else:
            break
    anchors.reverse()
    return anchors


def _fit_affine(points: list[tuple[float, float]]) -> tuple[float, float, list[float]]:
    """最小二乘 y = slope*x + intercept，返回 (slope, intercept, residuals)。"""
    k = len(points)
    if k == 1:
        x, y = points[0]
        return 1.0, y - x, [0.0]
    mx = sum(p[0] for p in points) / k
    my = sum(p[1] for p in points) / k
    var = sum((p[0] - mx) ** 2 for p in points)
    if var == 0:
        return 1.0, my - mx, [p[1] - my for p in points]
    slope = sum((p[0] - mx) * (p[1] - my) for p in points) / var
    intercept = my - slope * mx
    residuals = [p[1] - (slope * p[0] + intercept) for p in points]
    return slope, intercept, residuals


def _robust_fit(points: list[tuple[float, float]]) -> tuple[float, float, list[float], list[tuple[float, float]]]:
    """反复按残差中位数剔除离群锚点，返回拟合参数与保留下来的点。"""
    kept = list(points)
    slope, intercept, residuals = _fit_affine(kept)
    for _ in range(3):
        if len(kept) <= 8:
            break
        med_abs = median(abs(r) for r in residuals)
        threshold = max(1_500.0, 4.0 * med_abs)
        filtered = [p for p, r in zip(kept, residuals) if abs(r) <= threshold]
        if len(filtered) == len(kept) or len(filtered) < 8:
            break
        kept = filtered
        slope, intercept, residuals = _fit_affine(kept)
    return slope, intercept, residuals, kept


def _piecewise_fit(
    anchors: list[tuple[float, float]], min_anchors: int
) -> list[tuple[float, float, float, float]]:
    """拟合分段映射，每段 (x_lo, x_hi, slope, intercept)；整体够准就只返回一段。"""
    slope, intercept, residuals, kept = _robust_fit(anchors)
    if median(abs(r) for r in residuals) <= 2_500.0 or len(kept) < 3 * min_anchors:
        return [(anchors[0][0], anchors[-1][0], slope, intercept)]

    def split_score(seg: list[tuple[float, float]]) -> float:
        _, _, res, _ = _robust_fit(seg)
        return median(abs(r) for r in res)

    best_k, best_score = None, split_score(kept)
    for k in range(min_anchors, len(kept) - min_anchors):
        score = (split_score(kept[:k]) * k + split_score(kept[k:]) * (len(kept) - k)) / len(kept)
        if score < best_score:
            best_k, best_score = k, score
    if best_k is None or best_score > 0.5 * median(abs(r) for r in residuals):
        return [(anchors[0][0], anchors[-1][0], slope, intercept)]

    left, right = kept[:best_k], kept[best_k:]
    sl, ic, _, _ = _robust_fit(left)
    sr, ir, _, _ = _robust_fit(right)
    return [
        (left[0][0], left[-1][0], sl, ic),
        (right[0][0], right[-1][0], sr, ir),
    ]


@dataclass
class AlignmentReport:
    applied: bool
    aligned_cues: list[dict] = field(default_factory=list)
    confidence: float = 0.0
    matched_tokens: int = 0
    srt_tokens: int = 0
    match_ratio: float = 0.0
    median_residual_ms: float = 0.0
    segments: int = 0
    likely_wrong_episode: bool = False
    reason: str = ""
    # (x_lo, x_hi, slope, intercept)，plan_items 的时间戳也要用同一套映射
    pieces: list[tuple[float, float, float, float]] = field(default_factory=list)

    def map_time(self, ms: float) -> int:
        if not self.pieces:
            return round(ms)
        seg = next((p for p in self.pieces if p[0] <= ms <= p[1]), None)
        if seg is None:
            seg = self.pieces[0] if ms < self.pieces[0][0] else self.pieces[-1]
        return round(seg[2] * ms + seg[3])


def align(cues: list[dict], words: list[ASRWord], *, min_anchors: int = 12) -> AlignmentReport:
    srt_tokens = _build_srt_tokens(cues)
    asr_tokens = _build_asr_tokens(words)
    if not srt_tokens or not asr_tokens:
        return AlignmentReport(False, reason="字幕或 ASR 没有可用 token，无法对齐")

    anchors = _sequence_align(srt_tokens, asr_tokens)
    if len(anchors) < min_anchors:
        return AlignmentReport(
            False,
            matched_tokens=len(anchors),
            srt_tokens=len(srt_tokens),
            likely_wrong_episode=True,
            reason=f"锚点只有 {len(anchors)} 个（至少需要 {min_anchors}），字幕和画面大概率不是同一段内容",
        )

    pieces = _piecewise_fit(anchors, min_anchors)
    # 用全部锚点在最终分段映射上的残差衡量精度
    residual_all = []
    for x, y in anchors:
        seg = next((p for p in pieces if p[0] <= x <= p[1]), pieces[-1])
        residual_all.append(abs(y - (seg[2] * x + seg[3])))
    med_res = median(residual_all)

    matched = len(anchors)
    ratio = matched / len(srt_tokens)
    # 部分音频（只录了前几分钟）时原始 ratio 天然偏低，按「音频覆盖范围内的 token」折算
    covered = sum(1 for t in srt_tokens if t[1] <= asr_tokens[-1][2])
    effective_ratio = matched / max(1, min(len(srt_tokens), covered or len(srt_tokens)))
    confidence = min(1.0, effective_ratio) * max(0.5, min(1.0, 1.0 - med_res / 3_000.0))

    # 真实错位只有 24/25 fps（slope≈0.96）或轻微加速（≈1.04）这种量级。
    # slope 离谱说明锚点的 x 几乎重合（字幕时间戳本身坏了 / 被压成一秒内），
    # 这种拟合拿去改时间轴只会把字幕全推到片头，必须拒绝。
    bad_seg = next((p for p in pieces if not 0.85 <= p[2] <= 1.20), None)
    if bad_seg is not None:
        return AlignmentReport(
            False,
            confidence=confidence,
            matched_tokens=matched,
            srt_tokens=len(srt_tokens),
            match_ratio=ratio,
            median_residual_ms=med_res,
            likely_wrong_episode=False,
            reason=(
                f"拟合出的时间缩放 slope={bad_seg[2]:.2f} 不合理（正常 0.96 / 1.04 量级），"
                "字幕时间戳可能本身就有问题"
            ),
        )

    if effective_ratio < 0.35:
        return AlignmentReport(
            False,
            confidence=confidence,
            matched_tokens=matched,
            srt_tokens=len(srt_tokens),
            match_ratio=ratio,
            median_residual_ms=med_res,
            likely_wrong_episode=True,
            reason=f"token 匹配率只有 {effective_ratio:.0%}，字幕和当前视频不是同一集",
        )

    aligned = []
    for cue in cues:
        mid = (cue["start_ms"] + cue["end_ms"]) / 2.0
        seg = next((p for p in pieces if p[0] <= mid <= p[1]), None)
        if seg is None:
            seg = pieces[0] if mid < pieces[0][0] else pieces[-1]
        _, _, slope, intercept = seg
        start = max(0, round(slope * cue["start_ms"] + intercept))
        end = max(start + 100, round(slope * cue["end_ms"] + intercept))
        aligned.append({**cue, "start_ms": start, "end_ms": end})

    return AlignmentReport(
        applied=True,
        aligned_cues=aligned,
        confidence=confidence,
        matched_tokens=matched,
        srt_tokens=len(srt_tokens),
        match_ratio=ratio,
        median_residual_ms=med_res,
        segments=len(pieces),
        pieces=pieces,
    )
