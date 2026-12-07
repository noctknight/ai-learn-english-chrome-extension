"""校准记录：同一集第二次进来直接套用偏移，不重录音、不重算 ASR。"""
from types import SimpleNamespace

from conftest import client
from app.database import SessionLocal
from app.models import AlignmentRecord, LearningPlan
from app.routers import subtitles as sub_router
from app.subtitles import asr, service

from test_align_api import _make_plan, _offset_words, _write_srt

EP_URL = "https://www.iqiyi.com/v_abc123.html?vfrm=2-3-0-1&t=1700000000"
EP_URL_SAME = "https://www.iqiyi.com/v_abc123.html?vfrm=9-9-9-9"
EP2_URL = "https://www.iqiyi.com/v_ep2only.html?t=1"


def _patch_ffmpeg(monkeypatch):
    monkeypatch.setattr(
        sub_router.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout=b"wav", stderr=b""),
    )


def _align_once(pid, cwd_srt, url=EP_URL):
    cues = service.parse_srt(cwd_srt)
    return client.post(
        "/subtitles/align",
        data={"plan_id": pid, "video_url": url},
        files={"audio": ("tab.webm", b"rec", "audio/webm")},
    )


def test_second_visit_reuses_record_without_audio(tmp_path, monkeypatch):
    srt = tmp_path / "ep1.srt"
    cues = _write_srt(srt)
    pid = _make_plan(srt)
    _patch_ffmpeg(monkeypatch)

    calls = {"n": 0}

    def fake_transcribe(b, engine=None):
        calls["n"] += 1
        return asr.ASRResult(_offset_words(cues, 3_000), 0, ""), "whisper"

    monkeypatch.setattr(sub_router.asr, "transcribe_auto", fake_transcribe)

    first = _align_once(pid, srt)
    assert first.status_code == 200, first.text
    assert first.json()["cached"] is False
    assert first.json()["engine"] == "whisper"
    assert first.json()["model"].startswith("whisper:")
    item_after_first = _first_item(pid)

    # 第二次：同一集（不同跟踪参数），不传音频，直接命中记录
    second = _align_once(pid, srt, url=EP_URL_SAME)
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["cached"] is True
    assert body["pieces"] == first.json()["pieces"]
    assert calls["n"] == 1, "命中记录后不应该再跑 ASR"
    # 不能二次叠加偏移
    assert _first_item(pid) == item_after_first


def test_alignment_lookup_and_reset(tmp_path, monkeypatch):
    srt = tmp_path / "ep2.srt"
    cues = _write_srt(srt)
    pid = _make_plan(srt)
    _patch_ffmpeg(monkeypatch)
    monkeypatch.setattr(
        sub_router.asr,
        "transcribe_auto",
        lambda b, engine=None: (asr.ASRResult(_offset_words(cues, -2_000), 0, ""), "whisper"),
    )

    miss = client.get("/subtitles/alignment", params={"plan_id": pid, "video_url": EP2_URL})
    assert miss.status_code == 200 and miss.json()["found"] is False

    assert _align_once(pid, srt, url=EP2_URL).status_code == 200
    hit = client.get("/subtitles/alignment", params={"plan_id": pid, "video_url": EP2_URL + "&vfrm=1"})
    assert hit.status_code == 200
    data = hit.json()
    assert data["found"] is True
    assert data["video_key"] == "https://www.iqiyi.com/v_ep2only.html"
    assert data["offset_ms"] is not None and data["offset_ms"] < 0
    assert data["applied_count"] == 0

    listed = client.get("/subtitles/alignments", params={"plan_id": pid})
    assert listed.status_code == 200 and listed.json()["count"] == 1

    before_reset = _first_item(pid)
    assert before_reset < 500  # 3000ms 的 cue 被整体前移 2 秒

    reset = client.post(
        "/subtitles/alignment/reset",
        data={"plan_id": pid, "video_url": EP2_URL, "all_models": True},
    )
    assert reset.status_code == 200, reset.text
    assert reset.json()["removed"] == 1

    db = SessionLocal()
    try:
        plan = db.get(LearningPlan, pid)
        assert plan.subtitle_path == str(srt), "reset 后应指回原始字幕"
        assert db.query(AlignmentRecord).filter_by(plan_id=pid).count() == 0
    finally:
        db.close()
    assert _first_item(pid) == 0, "reset 后时间轴要恢复成原始值"


def test_align_without_record_requires_audio(tmp_path):
    srt = tmp_path / "ep3.srt"
    _write_srt(srt)
    pid = _make_plan(srt)
    resp = client.post("/subtitles/align", data={"plan_id": pid, "video_url": "https://x/y"})
    assert resp.status_code == 400
    assert "录音" in resp.json()["detail"]


def _first_item(pid: int) -> int:
    db = SessionLocal()
    try:
        plan = db.get(LearningPlan, pid)
        return min(plan.items, key=lambda i: i.seq).start_ms
    finally:
        db.close()


def test_other_plan_reuses_record_and_reset_restores_it(tmp_path, monkeypatch):
    """同一部片的另一个计划：套用记录后时间轴要对，reset 要能精确还原。"""
    srt_a = tmp_path / "share_a.srt"
    srt_b = tmp_path / "share_b.srt"
    cues = _write_srt(srt_a)
    srt_b.write_text(srt_a.read_text(encoding="utf-8"), encoding="utf-8")
    pid_a = _make_plan(srt_a)
    pid_b = _make_plan(srt_b)
    _patch_ffmpeg(monkeypatch)
    monkeypatch.setattr(
        sub_router.asr,
        "transcribe_auto",
        lambda b, engine=None: (asr.ASRResult(_offset_words(cues, 3_000), 0, ""), "whisper"),
    )
    url = "https://www.iqiyi.com/v_share.html?x=1"
    assert _align_once(pid_a, srt_a, url=url).status_code == 200
    assert _first_item(pid_a) > 2_500

    applied = client.post("/subtitles/alignment/apply", data={"plan_id": pid_b, "video_url": url})
    assert applied.status_code == 200, applied.text
    assert _first_item(pid_b) == _first_item(pid_a)

    reset = client.post(
        "/subtitles/alignment/reset",
        data={"plan_id": pid_b, "video_url": url, "all_models": True},
    )
    assert reset.status_code == 200, reset.text
    assert _first_item(pid_b) == 0
    # 计划 A 自己的记录也一起被清了，但它的时间轴由基线精确还原
    assert _first_item(pid_a) == 0
