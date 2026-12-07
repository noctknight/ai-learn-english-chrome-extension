"""对齐引擎的五种场景：固定偏移、线性漂移、剪辑跳变、选错集、只录到前半段。"""
from app.subtitles import alignment as al
from app.subtitles.asr import ASRWord

_POOL = (
    "morning school garden window river rabbit letter number picture kitchen "
    "pencil evening family brother sister teacher station market bridge forest "
    "yellow silver happy careful quiet bright gentle winter summer basket pocket "
    "story friend music dinner window bicycle doctor animal flower blanket"
).split()

_OTHER = (
    "galaxy rocket planet engine captain helmet oxygen asteroid shuttle radar "
    "gravity orbit launch module panel lunar solar comet meteor nebula antenna"
).split()


def _make_cues(word_pool, *, count=120, gap=11_000, dur=5_000):
    cues = []
    for i in range(count):
        words = [word_pool[(i * 3 + k) % len(word_pool)] for k in range(3)]
        cues.append(
            {
                "index": i + 1,
                "start_ms": i * gap,
                "end_ms": i * gap + dur,
                "english": " ".join(words),
                "chinese": "",
            }
        )
    return cues


def _make_words(cues, transform, *, upto=None):
    words = []
    for cue in cues[:upto]:
        toks = al.tokenize(cue["english"])
        span = cue["end_ms"] - cue["start_ms"]
        for k, tok in enumerate(toks):
            s = cue["start_ms"] + round(k * span / len(toks))
            e = cue["start_ms"] + round((k + 1) * span / len(toks))
            words.append(ASRWord(tok, transform(s), transform(e)))
    return words


def test_fixed_offset():
    cues = _make_cues(_POOL)
    words = _make_words(cues, lambda t: t + 3_000)
    rep = al.align(cues, words)
    assert rep.applied, rep.reason
    assert rep.segments == 1
    assert rep.median_residual_ms < 400
    first = rep.aligned_cues[0]
    assert abs(first["start_ms"] - 3_000) < 250


def test_linear_drift():
    cues = _make_cues(_POOL)
    words = _make_words(cues, lambda t: round(t * 1.0417))
    rep = al.align(cues, words)
    assert rep.applied, rep.reason
    assert rep.median_residual_ms < 600
    last = rep.aligned_cues[-1]
    assert abs(last["end_ms"] - round(cues[-1]["end_ms"] * 1.0417)) < 1_500


def test_piecewise_cut():
    cues = _make_cues(_POOL)

    def f(t):
        return t if t < 60 * 11_000 else t + 20_000

    words = _make_words(cues, f)
    rep = al.align(cues, words)
    assert rep.applied, rep.reason
    assert rep.segments == 2
    assert rep.median_residual_ms < 800
    late = rep.aligned_cues[100]
    assert abs(late["start_ms"] - (cues[100]["start_ms"] + 20_000)) < 1_000


def test_wrong_episode():
    cues = _make_cues(_POOL)
    other_cues = _make_cues(_OTHER)
    words = _make_words(other_cues, lambda t: t)
    rep = al.align(cues, words)
    assert not rep.applied
    assert rep.likely_wrong_episode


def test_partial_audio_still_aligns():
    cues = _make_cues(_POOL)
    words = _make_words(cues, lambda t: t + 3_000, upto=30)
    rep = al.align(cues, words)
    assert rep.applied, rep.reason
    assert rep.median_residual_ms < 500
    first = rep.aligned_cues[0]
    assert abs(first["start_ms"] - 3_000) < 300


def test_transcript_similarity_distinguishes_versions():
    a = "the quick brown fox jumps over the lazy dog"
    assert al.transcript_similarity(a, a) > 0.99
    assert al.transcript_similarity(a, "rocket leaves orbit at dawn") < 0.35


def test_rejects_absurd_slope_when_cue_times_collapsed():
    """字幕时间戳本身坏掉（多条 cue 挤在同一秒）时，拟合出 slope≈900 不能硬套。"""
    cues = _make_cues(_POOL, count=40, gap=2, dur=1)   # 全部挤在 80ms 内
    words = _make_words(cues, lambda t: t * 300, upto=40)  # 真实语音铺开成几十秒
    rep = al.align(cues, words)
    assert not rep.applied
    assert "slope" in rep.reason
