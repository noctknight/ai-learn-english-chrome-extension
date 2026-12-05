"""多用户档案：CRUD、计划与学习记录隔离、首个档案认领老数据。"""
from conftest import client

from app.database import SessionLocal
from app.models import LearningPlan, PlanItem, StudySession, User


def _new_profile(name: str, level: str = "beginner", age: int | None = None) -> dict:
    payload = {"name": name, "english_level": level}
    if age is not None:
        payload["age"] = age
    resp = client.post("/profiles", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _h(pid: int) -> dict:
    return {"X-Profile-Id": str(pid)}


def test_profile_crud():
    p = _new_profile("小雨-crud", "beginner", 7)
    assert p["level_label"] == "初级" and p["age"] == 7

    listed = client.get("/profiles").json()
    assert any(x["id"] == p["id"] for x in listed)

    resp = client.patch(f"/profiles/{p['id']}", json={"name": "小雨改名", "english_level": "elementary"})
    assert resp.status_code == 200
    assert resp.json()["name"] == "小雨改名"
    assert resp.json()["level_label"] == "进阶"

    # 自评水平在还没跟读记录时决定起步句长
    prof = client.get("/learning/profile", headers=_h(p["id"])).json()
    assert prof["level"] == "elementary"
    assert prof["target_words"] == [5, 11]
    assert "档案" in prof["comment"]


def test_plans_isolated_between_profiles():
    a = _new_profile("计划-A", "starter")
    b = _new_profile("计划-B", "intermediate")

    db = SessionLocal()
    try:
        plan_a = LearningPlan(user_id=a["id"], title="Isolation Film A", item_count=1)
        plan_b = LearningPlan(user_id=b["id"], title="Isolation Film B", item_count=1)
        db.add_all([plan_a, plan_b])
        db.flush()
        db.add(PlanItem(plan_id=plan_a.id, seq=1, start_ms=0, end_ms=1000,
                        english="Hello A", chinese="你好 A"))
        db.add(PlanItem(plan_id=plan_b.id, seq=1, start_ms=0, end_ms=1000,
                        english="Hello B", chinese="你好 B"))
        db.commit()
        id_a, id_b = plan_a.id, plan_b.id
    finally:
        db.close()

    titles_a = {p["title"] for p in client.get("/plans", headers=_h(a["id"])).json()}
    titles_b = {p["title"] for p in client.get("/plans", headers=_h(b["id"])).json()}
    assert "Isolation Film A" in titles_a and "Isolation Film B" not in titles_a
    assert "Isolation Film B" in titles_b and "Isolation Film A" not in titles_b

    # 匹配与开课都按档案隔离
    assert client.get("/plans/next", params={"title": "Isolation Film B"},
                      headers=_h(a["id"])).status_code == 404
    assert client.get("/plans/next", params={"title": "Isolation Film B"},
                      headers=_h(b["id"])).status_code == 200
    assert client.post(f"/plans/{id_b}/start", headers=_h(a["id"])).status_code == 404
    assert client.post(f"/plans/{id_a}/start", headers=_h(a["id"])).status_code == 200

    # 会话归属跟着计划走
    db = SessionLocal()
    try:
        owners = {s.plan_id: s.user_id for s in db.query(StudySession).all()}
        assert owners[id_a] == a["id"]
    finally:
        db.close()

    # 学习记录也只看自己的
    assert client.get("/learning/history", headers=_h(a["id"])).json() == []


def test_first_profile_adopts_orphan_plans():
    db = SessionLocal()
    try:
        db.query(User).delete()
        db.query(LearningPlan).update({LearningPlan.user_id: None}, synchronize_session=False)
        orphan = LearningPlan(title="Orphan Film", item_count=0)
        db.add(orphan)
        db.commit()
        orphan_id = orphan.id
    finally:
        db.close()

    first = _new_profile("第一个", "beginner")
    db = SessionLocal()
    try:
        assert db.get(LearningPlan, orphan_id).user_id == first["id"]
        assert db.query(User).count() == 1
    finally:
        db.close()
