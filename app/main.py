from fastapi import FastAPI

from .database import Base, engine
from .database import SessionLocal
from .routers import analysis, records, reviews, stats, users, words
from .seed import seed_database


def create_app() -> FastAPI:
    app = FastAPI(
        title="AI学习API",
        description="英语学习纯 API：台词分析、语音评估与 TTS、对错归因、记忆衰减复习",
        version="0.2.0",
    )

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seeded = seed_database(db)
        if seeded:
            print(f"已播种 {seeded} 个高频词")
    finally:
        db.close()

    app.include_router(analysis.router)
    app.include_router(users.router)
    app.include_router(words.router)
    app.include_router(reviews.router)
    app.include_router(records.router)
    app.include_router(stats.router)

    @app.get("/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    return app


app = create_app()
