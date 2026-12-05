"""Self-host worker：把学习事件异步落盘到宿主机本地。

- 队列 + 单后台线程，避免请求线程阻塞在写盘上；
- 数据写两处：SQLite（结构化查询）与 data/events/YYYY-MM-DD.jsonl（可追加快照）；
- 不依赖任何云服务，全部留在本机。
"""
import json
import queue
import threading
import time
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from ..config import settings
from ..database import SessionLocal
from ..models import StudyEvent


class LocalWorker:
    def __init__(self) -> None:
        self._queue: queue.Queue[dict] = queue.Queue(maxsize=5000)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.processed = 0
        self.failed = 0

    # ---- 生命周期 ----
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="local-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    # ---- 提交 ----
    def submit(self, task: dict) -> bool:
        try:
            self._queue.put_nowait(task)
            return True
        except queue.Full:
            self.failed += 1
            return False

    @property
    def pending(self) -> int:
        return self._queue.qsize()

    def drain(self, timeout: float = 3.0) -> bool:
        """等待队列清空（测试与优雅退出用）。"""
        deadline = time.time() + timeout
        while self._queue.qsize() > 0 and time.time() < deadline:
            time.sleep(0.05)
        return self._queue.qsize() == 0

    # ---- 主循环 ----
    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                task = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._handle(task)
                self.processed += 1
            except Exception as exc:  # worker 不应因单条失败而退出
                self.failed += 1
                self._append_jsonl({"error": str(exc), "task": task})
            finally:
                self._queue.task_done()

    def _handle(self, task: dict) -> None:
        kind = task.get("kind")
        if kind == "study_event":
            self._write_study_event(task)
        else:
            self._append_jsonl(task)

    def _write_study_event(self, task: dict) -> None:
        """事件表与 JSONL 由 worker 落盘；计划项/会话统计在请求线程即时更新。"""
        db = SessionLocal()
        try:
            event = StudyEvent(
                session_id=task["session_id"],
                plan_item_id=task["plan_item_id"],
                action=task.get("action", "read"),
                score=int(task.get("score", 0)),
                passed=bool(task.get("passed", False)),
                study_ms=int(task.get("study_ms", 0)),
                recognized_english=task.get("recognized_english", ""),
                feedback=task.get("feedback", ""),
            )
            db.add(event)
            db.commit()
            self._append_jsonl({"kind": "study_event", "event_id": event.id, **task})
        finally:
            db.close()

    def _append_jsonl(self, record: dict) -> None:
        base = Path(settings.data_dir) / "events"
        base.mkdir(parents=True, exist_ok=True)
        path = base / f"{datetime.now():%Y-%m-%d}.jsonl"
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


worker = LocalWorker()


def enqueue_study_event(**kwargs) -> bool:
    return worker.submit({"kind": "study_event", **kwargs})


def recent_events(limit: int = 50) -> list[dict]:
    """从本地库读最近事件，供统计与调试。"""
    db = SessionLocal()
    try:
        rows = db.execute(select(StudyEvent).order_by(StudyEvent.id.desc()).limit(limit)).scalars().all()
        return [
            {
                "id": r.id, "session_id": r.session_id, "plan_item_id": r.plan_item_id,
                "score": r.score, "passed": r.passed, "study_ms": r.study_ms,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    finally:
        db.close()
