import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .database import Base, SessionLocal, engine, ensure_sqlite_columns
from .routers import (
    analysis,
    learning,
    plan,
    profiles,
    records,
    reviews,
    session,
    stats,
    subtitles,
    users,
    words,
)
from .seed import seed_database
from .worker.local_worker import worker


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.worker_enabled:
        worker.start()
    yield
    if settings.worker_enabled:
        worker.drain(timeout=2.0)
        worker.stop()


def create_app() -> FastAPI:
    app = FastAPI(
        title="AI学习API",
        description="影片跟读学习：ReAct 计划生成、合法字幕、音频模型评分、本地 worker 落盘",
        version=settings.app_version,
        lifespan=lifespan,
    )

    # 本地服务，供 Chrome 插件与本机调试直连
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    Base.metadata.create_all(bind=engine)
    ensure_sqlite_columns()
    db = SessionLocal()
    try:
        seeded = seed_database(db)
        if seeded:
            print(f"已播种 {seeded} 个高频词")
    finally:
        db.close()

    for r in (
        analysis,
        users,
        profiles,
        words,
        reviews,
        records,
        plan,
        session,
        stats,
        learning,
        subtitles,
    ):
        app.include_router(r.router)

    @app.get("/health", tags=["meta"])
    def health():
        # port / service 是给插件自动发现用的：它在 10000-10049 里扫，只认 service 对得上的那个
        port = os.environ.get("VOCAB_RUNTIME_PORT", "").strip()
        return {
            "status": "ok",
            "service": "ai-english-coach",
            "port": int(port) if port.isdigit() else None,
            "chat_model": settings.chat_model,
            "audio_model": settings.audio_model,
            "worker_pending": worker.pending,
            "worker_processed": worker.processed,
        }

    @app.get("/version", tags=["meta"])
    def version():
        """插件进页面时对版本：低于 min 直接拦学习，低于 recommended 只提示。"""
        return {
            "server_version": settings.app_version,
            "min_extension_version": settings.min_extension_version,
            "recommended_extension_version": settings.recommended_extension_version,
            "extensions_url": "chrome://extensions/",
        }

    @app.get("/worker/status", tags=["meta"])
    def worker_status():
        return {
            "enabled": settings.worker_enabled,
            "pending": worker.pending,
            "processed": worker.processed,
            "failed": worker.failed,
        }

    return app


app = create_app()
