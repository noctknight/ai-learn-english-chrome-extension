"""复习落库、收尾小结、家长周报：三件事共用同一份学习记录与记忆状态。"""
from datetime import datetime, timedelta

from conftest import client

from app.database import SessionLocal
from app.learning import fsrs, reviews
from app.models import (
    LearningMemory, LearningPlan, PlanItem, SentenceReview, StudySession, User,
)


def _fixture(items: list[tuple[str, str, int]], user_id: int | None = None,
             started: datetime | None = None) -> tuple[int, int, list[int]]:
    """造一个计划 + 会话 + 每句一条学习记录，返回 (plan_id, session_id, item_ids)。"""
    db = SessionLocal()
    try:
        plan = LearningPlan(user_id=user_id, title="ReviewFixture", item_count=len(items))
        db.add(plan)
        db.flush()
        session = StudySession(user_id=user_id, plan_id=plan.id,
                               started_at=started or datetime.now(), watched_ms=12 * 60_000)
        db.add(session)
        db.flush()
        ids = []
        for seq, (en, zh, score) in enumerate(items, start=1):
            item = PlanItem(plan_id=plan.id, seq=seq, start_ms=seq * 10_000,
                            end_ms=seq * 10_000 + 3000, english=en, chinese=zh,
                            done=True, best_score=score, attempts=1)
            db.add(item)
            db.flush()
            ids.append(item.id)
            db.add(LearningMemory(plan_id=plan.id, plan_item_id=item.id, session_id=session.id,
                                  english=en, chinese=zh, score=score,
                                  passed=score >= 60, words_json='[{"word":"officer"}]'))
        db.commit()
        return plan.id, session.id, ids
    finally:
        db.close()


def test_record_upserts_and_stretches():
    db = SessionLocal()
    try:
        key = "Try everything you can!"
        first = reviews.record(db, user_id=None, english=key, score=82, plan_item_id=None)
        db.commit()
        assert first.reps == 1
        assert first.english_norm == fsrs.normalize(key)
        stable1 = first.stability

        now = datetime.now()
        second = reviews.record(db, user_id=None, english="try everything you can", score=86,
                                plan_item_id=None, now=now)
        db.commit()
        rows = db.query(SentenceReview).filter_by(english_norm=fsrs.normalize(key)).all()
        assert len(rows) == 1
        assert second.reps == 2
        assert second.stability > stable1
        assert second.due_at > now
    finally:
        db.close()


def test_due_item_map_matches_normalized_english():
    plan_id, _, ids = _fixture([("I am a police officer!", "我是警察", 88)])
    db = SessionLocal()
    try:
        item = db.get(PlanItem, ids[0])
        row = reviews.record(db, user_id=None, english=item.english, score=88, plan_item_id=item.id)
        row.due_at = datetime.now() - timedelta(hours=3)      # 强制到期
        db.commit()
        mapping = reviews.due_item_map(db, None, [item])
        assert ids[0] in mapping
        assert mapping[ids[0]].english_norm == fsrs.normalize(item.english)
    finally:
        db.close()


def test_session_summary_lists_learned_sentences():
    _, session_id, _ = _fixture([
        ("I am a police officer!", "我是警察", 88),
        ("Anyone can be anything.", "谁都能成为任何样子", 52),
    ])
    resp = client.get(f"/sessions/{session_id}/summary")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["learned"] == 2
    assert data["passed"] == 1
    assert data["avg_score"] == 70.0
    assert data["minutes"] == 12
    assert [i["start_ms"] for i in data["items"]] == [10_000, 20_000]
    assert data["title"] == "ReviewFixture"


def test_profile_report_totals_and_next_week():
    # 直接建档案行：走 /profiles 会触发「首个档案认领孤儿计划」，把别的用例的数据算进来
    db = SessionLocal()
    try:
        user = User(external_id=f"report-{datetime.now().timestamp()}", name="周报-小雨",
                    english_level="beginner")
        db.add(user)
        db.commit()
        profile = {"id": user.id}
    finally:
        db.close()
    today = datetime.now()
    _fixture([("Try everything.", "尽力尝试", 90)], user_id=profile["id"], started=today)
    _fixture([("I am a police officer!", "我是警察", 55)], user_id=profile["id"],
             started=today - timedelta(days=2))

    db = SessionLocal()
    try:
        # 三句到期待复习：两句逾期、一句三天后到期
        for text, offset in (("Try everything.", -1), ("I am a police officer!", -2),
                             ("Anyone can be anything.", 3)):
            row = reviews.record(db, user_id=profile["id"], english=text, score=70)
            row.due_at = today + timedelta(days=offset)
        db.commit()
    finally:
        db.close()

    resp = client.get(f"/profiles/{profile['id']}/report?days=7")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["total_learned"] == 2
    assert data["total_passed"] == 1
    assert data["total_sessions"] == 2
    assert data["total_minutes"] == 24
    assert data["avg_score"] == 72.5
    assert data["active_days"] == 2
    assert data["due_now"] == 2
    assert data["tracked_sentences"] == 3
    assert len(data["daily"]) == 7
    assert len(data["next_week"]) == 7

    # 下周计划从明天开始：第一格收逾期两句，三天后到期那句落在第三格
    assert data["next_week"][0]["due"] == 2
    assert data["next_week"][2]["due"] == 1
    assert data["next_week_due"] == 3
    assert data["next_week_new"] == 7 * data["next_week"][0]["new"]
    assert all(d["total"] == d["due"] + d["new"] for d in data["next_week"])

    # 弱词口径：没念好的句子里的重点词
    assert data["weak_words"] == [{"word": "officer", "count": 1}]


def test_end_session_records_watched_window():
    """结束会话带上窗口时长后，周报的「看了多久」才是家长设定值，而不是只累加跟读秒数。"""
    plan_id, session_id, _ = _fixture([("Try everything.", "尽力尝试", 80)])
    resp = client.post(f"/sessions/{session_id}/end", json={"watched_ms": 30 * 60_000})
    assert resp.status_code == 200, resp.text
    assert resp.json()["watched_ms"] == 30 * 60_000
    db = SessionLocal()
    try:
        assert db.get(StudySession, session_id).watched_ms == 30 * 60_000
    finally:
        db.close()


def test_watched_pulse_survives_without_end():
    """到点收尾只报时长、不结束会话，周报也要能看到这段观看时长。"""
    _, session_id, _ = _fixture([("Try everything.", "尽力尝试", 80)])
    resp = client.post(f"/sessions/{session_id}/watched", json={"watched_ms": 20 * 60_000})
    assert resp.status_code == 200, resp.text
    assert resp.json()["watched_ms"] == 20 * 60_000
    # 再报一次更小的值不回退
    again = client.post(f"/sessions/{session_id}/watched", json={"watched_ms": 60_000})
    assert again.json()["watched_ms"] == 20 * 60_000


def test_report_uses_manual_new_per_day():
    db = SessionLocal()
    try:
        user = User(external_id=f"newday-{datetime.now().timestamp()}", name="新句预算",
                    english_level="beginner")
        db.add(user)
        db.commit()
        uid = user.id
    finally:
        db.close()

    assert client.get(f"/profiles/{uid}").json()["new_per_day"] is None
    patched = client.patch(f"/profiles/{uid}", json={"new_per_day": 7})
    assert patched.status_code == 200, patched.text
    assert patched.json()["new_per_day"] == 7

    report = client.get(f"/profiles/{uid}/report?days=7").json()
    assert report["new_per_day"] == 7
    assert report["new_per_day_auto"] is False
    assert all(d["new"] == 7 for d in report["next_week"])

    # 0 = 交回自动
    client.patch(f"/profiles/{uid}", json={"new_per_day": 0})
    assert client.get(f"/profiles/{uid}").json()["new_per_day"] is None
    assert client.get(f"/profiles/{uid}/report?days=7").json()["new_per_day_auto"] is True
