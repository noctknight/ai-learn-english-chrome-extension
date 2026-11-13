from fastapi import FastAPI

from .database import Base, engine
from .database import SessionLocal
from .routers import reviews, stats, users, words
from .seed import seed_database


def create_app() -> FastAPI:
    app = FastAPI(
        title="AI学习API",
        description="英语学习纯 API：词频倒排、记忆衰减复习、大模型语音跟读/翻译判断",
        version="0.1.0",
    )

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seeded = seed_database(db)
        if seeded:
            print(f"已播种 {seeded} 个高频词")
    finally:
        db.close()

    app.include_router(users.router)
    app.include_router(words.router)
    app.include_router(reviews.router)
    app.include_router(stats.router)

    @app.get("/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    return app


app = create_app()
