from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="VOCAB_", extra="ignore")

    database_url: str = "sqlite:///./data/vocab.db"

    # 火山引擎方舟（Ark）配置，OpenAI 兼容接口
    llm_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    llm_api_key: str = ""
    llm_model: str = "doubao-seed-2-1-lite-260915"  # 也可填接入点 ID（ep-xxxx）
    llm_timeout_seconds: float = 30.0
    llm_enabled: bool = False

    # 中文释义语音合成（方舟 OpenAI 兼容 /audio/speech）
    tts_model: str = "doubao-seed-tts"
    tts_voice: str = "zh_female_vv_uranus_bigtts"
    tts_format: str = "mp3"

    # 跟读判定通过线（0-100）
    pass_score: int = 70


settings = Settings()
