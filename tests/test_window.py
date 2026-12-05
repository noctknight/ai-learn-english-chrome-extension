"""今日时长：开课时算时间窗、到点续延，窗口只影响今天这一段。"""
from conftest import client

from app.database import SessionLocal
from app.models import LearningPlan, PlanItem, StudySession


def _plan(items: list[tuple[int, int]]) -> int:
    """造一个只有时间轴的迷你计划，返回 plan_id。"""
    db = SessionLocal()
    try:
        plan = LearningPlan(title="WindowFixture", item_count=len(items))
        db.add(plan)
        db.flush()
        for seq, (start, end) in enumerate(items, start=1):
            db.add(PlanItem(plan_id=plan.id, seq=seq, start_ms=start, end_ms=end,
                            english=f"sentence {seq}", chinese=f"第 {seq} 句"))
        db.commit()
        return plan.id
    finally:
        db.close()


def test_start_session_window_from_resume_point():
    plan_id = _plan([(0, 2000), (60_000, 62_000), (3_600_000, 3_602_000)])
    # 第一条学完了，续播应从第二条开始
    db = SessionLocal()
    try:
        first = db.query(PlanItem).filter_by(plan_id=plan_id).order_by(PlanItem.seq).first()
        first.done = True
        db.commit()
    finally:
        db.close()

    resp = client.post(f"/plans/{plan_id}/start", json={"duration_minutes": 20})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["window_start_ms"] == 60_000          # 从没学完的那句开始
    assert data["window_end_ms"] == 60_000 + 20 * 60_000
    assert data["resume_item_id"] is not None
    assert len(data["items"]) == 3


def test_window_capped_by_last_item():
    plan_id = _plan([(0, 2000), (60_000, 62_000)])
    data = client.post(f"/plans/{plan_id}/start", json={"duration_minutes": 120}).json()
    # 片子只有两句：窗口不该跑到最后一句之后一分钟以外
    assert data["window_end_ms"] == 62_000 + 60_000


def test_extend_window():
    plan_id = _plan([(0, 2000), (60_000, 62_000), (3_600_000, 3_602_000)])
    started = client.post(f"/plans/{plan_id}/start", json={"duration_minutes": 20}).json()
    sid = started["session_id"]
    resp = client.post(f"/sessions/{sid}/window", json={"extra_minutes": 15})
    assert resp.status_code == 200, resp.text
    assert resp.json()["window_end_ms"] == started["window_end_ms"] + 15 * 60_000

    db = SessionLocal()
    try:
        row = db.get(StudySession, sid)
        assert row.window_end_ms == started["window_end_ms"] + 15 * 60_000
    finally:
        db.close()


def test_start_without_duration_covers_whole_plan():
    plan_id = _plan([(0, 2000), (60_000, 62_000)])
    data = client.post(f"/plans/{plan_id}/start", json={}).json()
    assert data["window_start_ms"] == 0
    assert data["window_end_ms"] == 62_000 + 60_000
