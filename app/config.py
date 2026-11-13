from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="VOCAB_", extra="ignore")

    database_url: str = "sqlite:///./data/vocab.db"

    # OpenAI 兼容 LLM 配置（可指向 DeepSeek / 豆包 / OpenAI 等）
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_timeout_seconds: float = 15.0
    llm_enabled: bool = False

    # 跟读判定通过线（0-100）
    pass_score: int = 70


settings = Settings()
