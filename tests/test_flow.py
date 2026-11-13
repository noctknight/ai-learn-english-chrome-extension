from datetime import datetime, timedelta

from conftest import client


def _create_user():
    resp = client.post("/users", json={"external_id": "kid-002", "name": "小测试"})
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


def test_pronunciation_wrong_sets_short_interval(monkeypatch):
    from app import llm

    monkeypatch.setattr(
        llm,
        "evaluate_pronunciation",
        lambda *a, **k: {"score": 25, "passed": False, "feedback": "再试一次"},
    )
    uid = _create_user()
    word_id = client.get("/words").json()[0]["id"]
    resp = client.post(
        f"/users/{uid}/reviews/pronunciation",
        data={"word_id": word_id, "target_text": "the"},
        files={"audio": ("read.wav", b"RIFFfake-audio-bytes", "audio/wav")},
    )
    body = resp.json()
    assert resp.status_code == 200
    assert body["passed"] is False
    assert body["know_flag"] is False
    due = datetime.fromisoformat(body["next_due_at"])
    assert due <= datetime.now() + timedelta(minutes=11)


def test_pronunciation_correct_grows_interval(monkeypatch):
    from app import llm

    monkeypatch.setattr(
        llm,
        "evaluate_pronunciation",
        lambda *a, **k: {"score": 95, "passed": True, "feedback": "很棒"},
    )
    uid = _create_user()
    word_id = client.get("/words").json()[1]["id"]
    resp = client.post(
        f"/users/{uid}/reviews/pronunciation",
        data={"word_id": word_id, "target_text": "be"},
        files={"audio": ("read.wav", b"RIFFfake", "audio/wav")},
    )
    body = resp.json()
    assert body["passed"] is True
    due = datetime.fromisoformat(body["next_due_at"])
    assert due >= datetime.now() + timedelta(hours=20)


def test_meaning_submission(monkeypatch):
    from app import llm

    monkeypatch.setattr(
        llm,
        "evaluate_meaning",
        lambda *a, **k: {"score": 88, "passed": True, "feedback": "理解正确"},
    )
    uid = _create_user()
    word_id = client.get("/words").json()[52]["id"]
    resp = client.post(
        f"/users/{uid}/reviews/meaning",
        json={"word_id": word_id, "user_answer": "时间，比如 what time is it"},
    )
    assert resp.status_code == 200
    assert resp.json()["passed"] is True


def test_unconfigured_llm_returns_502():
    # 未 mock 且测试环境未配置 LLM：直接报错，不做降级
    uid = _create_user()
    word_id = client.get("/words").json()[0]["id"]
    resp = client.post(
        f"/users/{uid}/reviews/pronunciation",
        data={"word_id": word_id, "target_text": "the"},
        files={"audio": ("read.wav", b"RIFFfake", "audio/wav")},
    )
    assert resp.status_code == 502


def test_unknown_word_priority_in_queue(monkeypatch):
    from app import llm

    monkeypatch.setattr(
        llm,
        "evaluate_pronunciation",
        lambda *a, **k: {"score": 10, "passed": False, "feedback": "错"},
    )
    uid = _create_user()
    words = client.get("/words", params={"limit": 2}).json()
    client.post(
        f"/users/{uid}/reviews/pronunciation",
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
