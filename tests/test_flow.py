from datetime import datetime, timedelta

from conftest import client


def _verdict(p_passed: bool, m_passed: bool) -> dict:
    return {
        "recognized_english": "the",
        "recognized_chinese": "这；那",
        "pronunciation": {"score": 90 if p_passed else 20, "passed": p_passed, "feedback": "发音反馈"},
        "meaning": {"score": 90 if m_passed else 20, "passed": m_passed, "feedback": "含义反馈"},
        "overall_feedback": "总体反馈",
    }


def _create_user():
    resp = client.post("/users", json={"external_id": "kid-003", "name": "小测试"})
    assert resp.status_code == 201
    return resp.json()["id"]


def test_words_ordered_by_rank():
    resp = client.get("/words", params={"limit": 5})
    ranks = [w["rank"] for w in resp.json()]
    assert ranks == [1, 2, 3, 4, 5]
    assert resp.json()[0]["word"] == "the"


def test_due_queue_contains_new_words():
    uid = _create_user()
    resp = client.get(f"/users/{uid}/reviews/due", params={"limit": 3})
    assert len(resp.json()) == 3
    assert resp.json()[0]["status"] == "new"


def test_speech_both_passed_grows_interval(monkeypatch):
    from app import llm

    monkeypatch.setattr(llm, "evaluate_speech", lambda *a, **k: _verdict(True, True))
    uid = _create_user()
    word_id = client.get("/words").json()[0]["id"]
    resp = client.post(
        f"/users/{uid}/reviews/speech",
        data={"word_id": word_id, "target_text": "the"},
        files={"audio": ("read.wav", b"RIFFfake-audio", "audio/wav")},
    )
    body = resp.json()
    assert resp.status_code == 200
    assert body["overall_passed"] is True
    assert body["know_flag"] is True
    assert len(body["log_ids"]) == 2
    assert body["recognized_chinese"] == "这；那"
    due = datetime.fromisoformat(body["next_due_at"])
    assert due >= datetime.now() + timedelta(hours=20)


def test_speech_partial_failure_resets_interval(monkeypatch):
    from app import llm

    # 发音过了但翻译错了：整体不通过
    monkeypatch.setattr(llm, "evaluate_speech", lambda *a, **k: _verdict(True, False))
    uid = _create_user()
    word_id = client.get("/words").json()[1]["id"]
    resp = client.post(
        f"/users/{uid}/reviews/speech",
        data={"word_id": word_id, "target_text": "be"},
        files={"audio": ("read.wav", b"RIFFfake", "audio/wav")},
    )
    body = resp.json()
    assert body["overall_passed"] is False
    assert body["know_flag"] is False
    assert body["meaning"]["passed"] is False
    due = datetime.fromisoformat(body["next_due_at"])
    assert due <= datetime.now() + timedelta(minutes=11)


def test_unconfigured_llm_returns_502():
    uid = _create_user()
    word_id = client.get("/words").json()[0]["id"]
    resp = client.post(
        f"/users/{uid}/reviews/speech",
        data={"word_id": word_id, "target_text": "the"},
        files={"audio": ("read.wav", b"RIFFfake", "audio/wav")},
    )
    assert resp.status_code == 502


def test_unknown_word_priority_in_queue(monkeypatch):
    from app import llm

    monkeypatch.setattr(llm, "evaluate_speech", lambda *a, **k: _verdict(False, False))
    uid = _create_user()
    words = client.get("/words", params={"limit": 2}).json()
    client.post(
        f"/users/{uid}/reviews/speech",
        data={"word_id": words[0]["id"], "target_text": "the"},
        files={"audio": ("a.wav", b"x", "audio/wav")},
    )

    from app.database import SessionLocal
    from app.models import UserWordState

    db = SessionLocal()
    state = db.query(UserWordState).filter_by(word_id=words[0]["id"]).first()
    state.due_at = datetime.now() - timedelta(minutes=1)
    db.commit()
    db.close()

    queue = client.get(f"/users/{uid}/reviews/due").json()
    assert queue[0]["word_id"] == words[0]["id"]
    assert queue[0]["know_flag"] is False


def test_stats():
    uid = _create_user()
    resp = client.get(f"/users/{uid}/stats")
    assert resp.json()["total_words"] >= 100
