from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "GENESIS"
    APP_VERSION: str = "0.1.0"
    ENVIRONMENT: str = "development"
    DEBUG: bool = True
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:3000"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-4-hydrogen"
    DATABASE_URL: str = ""
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_WEBHOOK_SECRET: str = ""
    TELEGRAM_ALLOWED_CHAT_IDS: str = ""
    TTS_VOICE: str = "es-CO-GonzaloNeural"
    TTS_RATE: str = "+0%"
    TTS_PITCH: str = "+0Hz"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origins_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.CORS_ORIGINS.split(",")
            if origin.strip()
        ]

    @property
    def telegram_allowed_chat_ids_set(self) -> set[int]:
        allowed: set[int] = set()
        for raw in self.TELEGRAM_ALLOWED_CHAT_IDS.split(","):
            item = raw.strip()
            if not item:
                continue
            try:
                allowed.add(int(item))
            except ValueError:
                continue
        return allowed


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
