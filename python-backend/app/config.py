from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # App metadata
    app_name: str = "Voice Pipeline API"
    app_version: str = "0.1.0"
    debug: bool = False

    # OpenAI Realtime
    openai_api_key: str
    openai_realtime_model: str = "gpt-realtime"
    audio_format: str = "pcm16"
    sample_rate: int = 24000

    # Persistence & logging
    db_path: str = "./data/transcripts.db"
    log_level: str = "INFO"

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()
