"""/subtitles/align 端到端（ASR 与 ffmpeg 打桩，校验 SRT 与 plan_items 一起被重写）。"""
from types import SimpleNamespace

from conftest import client
from app.database import SessionLocal
from app.models import LearningPlan, PlanItem
from app.routers import subtitles as sub_router
from app.subtitles import asr, service

_WORDS = (
    "morning school garden window river rabbit letter number picture kitchen "
    "pencil evening family brother sister teacher station market bridge forest"
).split()


def _write_srt(path) -> list[dict]:
    blocks = []
    for i in range(15):
        start = i * 11_000
        end = start + 5_000
        text = " ".join(_WORDS[(i * 3 + k) % len(_WORDS)] for k in range(3))
        blocks.append(
            f"{i + 1}\n{service._fmt_ts(start)} --> {service._fmt_ts(end)}\n{text}"
        )
    path.write_text("\n\n".join(blocks), encoding="utf-8")
    return service.parse_srt(path)


def _offset_words(cues, offset):
    out = []
    for cue in cues:
        toks = service.tokenize(cue["english"]) if hasattr(service, "tokenize") else None
    # 对齐引擎自带 tokenize，直接按 cue 文本造词，时间整体平移
    from app.subtitles.alignment import tokenize

    for cue in cues:
        toks = tokenize(cue["english"])
        span = cue["end_ms"] - cue["start_ms"]
        for k, tok in enumerate(toks):
            s = cue["start_ms"] + round(k * span / len(toks)) + offset
            e = cue["start_ms"] + round((k + 1) * span / len(toks)) + offset
            out.append(asr.ASRWord(tok, s, e))
    return out


def _make_plan(srt_path):
    db = SessionLocal()
    try:
        plan = LearningPlan(
            title="对齐测试片",
            subtitle_path=str(srt_path),
            status="ready",
            trace_json="[]",
        )
        db.add(plan)
        db.flush()
        for seq, cue in enumerate(_write_srt(srt_path), start=1):
            db.add(
                PlanItem(
                    plan_id=plan.id,
                    seq=seq,
                    start_ms=cue["start_ms"],
                    end_ms=cue["end_ms"],
                    english=cue["english"],
                )
            )
        db.commit()
        return plan.id
    finally:
        db.close()


def test_align_endpoint_rewrites_srt_and_items(tmp_path, monkeypatch):
    srt = tmp_path / "align_me.srt"
    cues = service.parse_srt(srt) if False else _write_srt(srt)
    pid = _make_plan(srt)

    monkeypatch.setattr(
        sub_router.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout=b"wav", stderr=b""),
    )
    monkeypatch.setattr(
        sub_router.asr,
        "transcribe_auto",
        lambda b, engine=None: (asr.ASRResult(_offset_words(cues, 3_000), 0, ""), "whisper"),
    )

    resp = client.post(
        "/subtitles/align",
        data={"plan_id": pid},
        files={"audio": ("tab.webm", b"rec", "audio/webm")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["segments"] == 1
    assert body["confidence"] > 0.8

    aligned = tmp_path / "align_me_aligned.srt"
    assert aligned.exists()
    new_cues = service.parse_srt(aligned)
    assert abs(new_cues[0]["start_ms"] - 3_000) < 300

    db = SessionLocal()
    try:
        plan = db.get(LearningPlan, pid)
        first = min(plan.items, key=lambda i: i.seq)
        assert abs(first.start_ms - 3_000) < 300
        assert plan.subtitle_path == str(aligned)
    finally:
        db.close()


def test_align_rejects_wrong_episode(tmp_path, monkeypatch):
    srt = tmp_path / "wrong.srt"
    cues = _write_srt(srt)
    pid = _make_plan(srt)

    monkeypatch.setattr(
        sub_router.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout=b"wav", stderr=b""),
    )
    other = [asr.ASRWord(tok, k * 1000, k * 1000 + 800)
             for k, tok in enumerate("galaxy rocket planet engine captain helmet".split())]
    monkeypatch.setattr(
        sub_router.asr, "transcribe_auto", lambda b, engine=None: (asr.ASRResult(other, 0, ""), "whisper")
    )

    resp = client.post(
        "/subtitles/align",
        data={"plan_id": pid},
        files={"audio": ("tab.webm", b"rec", "audio/webm")},
    )
    assert resp.status_code == 422
    assert "同一" in resp.json()["detail"]
