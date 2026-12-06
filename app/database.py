from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings

connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_sqlite_columns():
    """轻量迁移：给已存在的老库补新增列（SQLite 不支持 create_all 加列）。"""
    if not settings.database_url.startswith("sqlite"):
        return
    with engine.begin() as conn:
        rows = conn.exec_driver_sql("PRAGMA table_info(learning_plans)").fetchall()
        cols = {r[1] for r in rows}
        if cols and "aliases" not in cols:
            conn.exec_driver_sql(
                "ALTER TABLE learning_plans ADD COLUMN aliases TEXT DEFAULT '[]'"
            )
        rows = conn.exec_driver_sql("PRAGMA table_info(study_sessions)").fetchall()
        cols = {r[1] for r in rows}
        if cols and "ma_session_id" not in cols:
            conn.exec_driver_sql("ALTER TABLE study_sessions ADD COLUMN ma_session_id VARCHAR(64)")
        if cols:
            for col, ddl in (
                ("window_start_ms", "ALTER TABLE study_sessions ADD COLUMN window_start_ms INTEGER"),
                ("window_end_ms", "ALTER TABLE study_sessions ADD COLUMN window_end_ms INTEGER"),
            ):
                if col not in cols:
                    conn.exec_driver_sql(ddl)
        rows = conn.exec_driver_sql("PRAGMA table_info(users)").fetchall()
        cols = {r[1] for r in rows}
        if cols:
            for col, ddl in (
                ("age", "ALTER TABLE users ADD COLUMN age INTEGER"),
                ("english_level", "ALTER TABLE users ADD COLUMN english_level VARCHAR(16) DEFAULT 'beginner'"),
                ("new_per_day", "ALTER TABLE users ADD COLUMN new_per_day INTEGER"),
            ):
                if col not in cols:
                    conn.exec_driver_sql(ddl)
        rows = conn.exec_driver_sql("PRAGMA table_info(sentence_briefs)").fetchall()
        cols = {r[1] for r in rows}
        if cols:
            for col, ddl in (
                ("literal", "ALTER TABLE sentence_briefs ADD COLUMN literal VARCHAR(512) DEFAULT ''"),
                ("movie_note", "ALTER TABLE sentence_briefs ADD COLUMN movie_note VARCHAR(512) DEFAULT ''"),
                ("version", "ALTER TABLE sentence_briefs ADD COLUMN version INTEGER DEFAULT 0"),
            ):
                if col not in cols:
                    conn.exec_driver_sql(ddl)
