from datetime import datetime, timedelta

from conftest import client


def _speech_verdict(meaning_passed: bool) -> dict:
    return {
        "recognized_english": "the",
        "recognized_chinese": "这" if meaning_passed else "错误释义",
        "pronunciation": {"score": 90, "passed": True, "feedback": "发音OK"},
        "meaning": {"score": 90 if meaning_passed else 20, "passed": meaning_passed, "feedback": "释义反馈"},
        "correct_meaning": "这；那",
        "overall_feedback": "总体反馈",
    }


def _create_user():
    resp = client.post("/users", json={"external_id": "kid-004", "name": "小测试"})
    return resp.json()["id"]


# ---------- API1 ----------

def test_analyze_line(monkeypatch):
    from app import llm

    monkeypatch.setattr(
        llm,
        "analyze_line",
        lambda line: {"words": [{"word": "offer", "meaning": "提议"}], "sentences": [{"text": "make an offer"}]},
    )
    resp = client.post("/analysis/line", json={"line": "make him an offer"})
    assert resp.status_code == 200
    assert resp.json()["words"][0]["word"] == "offer"


def test_analyze_empty_line(monkeypatch):
    from app import llm

    monkeypatch.setattr(llm, "analyze_line", lambda line: {"words": [], "sentences": []})
    resp = client.post("/analysis/line", json={"line": ""})
    assert resp.json() == {"words": [], "sentences": []}


# ---------- API2 ----------

def test_speech_correct_meaning_no_correction(monkeypatch):
    from app import llm

    monkeypatch.setattr(llm, "evaluate_speech", lambda *a, **k: _speech_verdict(True))
    resp = client.post(
        "/learning/speech",
        data={"target_text": "the"},
        files={"audio": ("a.wav", b"RIFFfake", "audio/wav")},
    )
    body = resp.json()
    assert body["meaning"]["passed"] is True
    assert body["correction_audio_base64"] is None


def test_speech_wrong_meaning_returns_tts(monkeypatch):
    from app import llm

    monkeypatch.setattr(llm, "evaluate_speech", lambda *a, **k: _speech_verdict(False))
    monkeypatch.setattr(llm, "synthesize_speech", lambda text: b"tts-audio-bytes")
    resp = client.post(
        "/learning/speech",
        data={"target_text": "the"},
        files={"audio": ("a.wav", b"RIFFfake", "audio/wav")},
    )
    body = resp.json()
    assert body["meaning"]["passed"] is False
    assert body["correction_audio_base64"] is not None
    assert body["correction_audio_format"] == "mp3"


def test_speech_unconfigured_returns_502():
    resp = client.post(
        "/learning/speech",
        data={"target_text": "the"},
        files={"audio": ("a.wav", b"RIFFfake", "audio/wav")},
    )
    assert resp.status_code == 502


# ---------- API3 ----------

def test_record_attribution():
    uid = _create_user()
    resp = client.post(
        f"/users/{uid}/learning/records",
        json={
            "source_line": "make him an offer",
            "targets": [
                {"word": "offer", "correct": True, "detail": "掌握"},
                {"word": "refuse", "correct": False, "detail": "释义错误"},
            ],
        },
    )
    body = resp.json()
    assert body["recorded"] == 2
    states = {s["word"]: s for s in body["states"]}
    assert states["offer"]["know_flag"] is True
    assert states["refuse"]["know_flag"] is False
    due = datetime.fromisoformat(states["refuse"]["next_due_at"])
    assert due <= datetime.now() + timedelta(minutes=11)


def test_due_queue_and_stats():
    uid = _create_user()
    assert client.get(f"/users/{uid}/reviews/due").status_code == 200
    stats = client.get(f"/users/{uid}/stats").json()
    assert stats["total_words"] >= 100
