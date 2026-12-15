from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "GENESIS"
    APP_VERSION: str = "0.1.0"
    ENVIRONMENT: str = "development"
    GENESIS_MODE: str = "local"
    DEBUG: bool = True
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:3000"
    LLM_PROVIDER: str = "groq"
    GROQ_API_KEY: str = ""
    GROQ_BASE_URL: str = "https://api.groq.com/openai/v1"
    GROQ_MODEL: str = "openai/gpt-oss-120b"
    GROQ_FALLBACK_MODELS: str = "openai/gpt-oss-20b,llama-3.1-8b-instant"
    GROQ_TIMEOUT_SECONDS: float = 18.0
    GEMINI_API_KEY: str = ""
    ENABLE_GEMINI_FALLBACK: bool = False
    GEMINI_MODEL: str = "gemini-4-hydrogen"
    GEMINI_FALLBACK_MODELS: str = ""
    GEMINI_TIMEOUT_SECONDS: float = 18.0
    DATABASE_URL: str = ""
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_WEBHOOK_SECRET: str = ""
    TELEGRAM_ALLOWED_CHAT_IDS: str = ""
    TTS_VOICE: str = "es-CO-SalomeNeural"
    TTS_RATE: str = "+0%"
    TTS_PITCH: str = "+0Hz"
    TTS_PROVIDER: str = "edge"
    TTS_FALLBACK_ENABLED: bool = True
    ELEVENLABS_API_KEY: str = ""
    ELEVENLABS_VOICE_ID: str = ""
    ELEVENLABS_MODEL_ID: str = "eleven_flash_v2_5"
    ELEVENLABS_OUTPUT_FORMAT: str = "mp3_44100_128"
    ELEVENLABS_STABILITY: float = 0.5
    ELEVENLABS_SIMILARITY_BOOST: float = 0.75
    ELEVENLABS_STYLE: float = 0.0
    ELEVENLABS_TIMEOUT_SECONDS: float = 15.0
    VOSK_MODEL_PATH: str = "models/vosk-model-small-es-0.42"
    WAKE_WORDS: str = "génesis,genesis,jenesis"
    TAVILY_API_KEY: str = ""
    WEB_SEARCH_TIMEOUT_SECONDS: float = 8.0
    MCP_ENABLED: bool = True
    MCP_CONFIG_PATH: str = "mcp_servers.json"
    MCP_TIMEOUT_SECONDS: float = 30.0
    MCP_MAX_RESULT_CHARS: int = 1800
    GMAIL_SELF_EMAIL: str = ""
    CLI_AGENT_COMMAND: str = "ag"
    CLI_AGENT_CONTINUE_FLAG: str = "-c"
    CLI_AGENT_EXTRA_ARGS: str = "--output-format text --dangerously-skip-permissions"
    CLI_AGENT_TIMEOUT_SECONDS: int = 780
    CONSOLE_COMMAND_TIMEOUT_SECONDS: int = 60
    VISION_BASE_URL: str = "https://api.groq.com/openai/v1"
    VISION_API_KEY: str = ""
    VISION_MODEL: str = "qwen/qwen3.8-27b"
    VISION_MAX_WIDTH: int = 1280
    VISION_JPEG_QUALITY: int = 80
    VISION_MAX_TOKENS: int = 450
    VISION_TIMEOUT_SECONDS: int = 25
    GITHUB_MCP_ENABLED: bool = False
    GITHUB_PERSONAL_ACCESS_TOKEN: str = ""
    GITHUB_MCP_COMMAND: str = "github-mcp-server"
    GITHUB_MCP_PROFILE: str = "strict"
    GITHUB_MCP_READ_ONLY: bool = True
    GITHUB_MCP_TOOLSETS: str = "repos,pull_requests,actions,issues"
    GITHUB_DEFAULT_OWNER: str = ""
    GITHUB_MAIN_BRANCH: str = "master"
    GITHUB_STAGING_BRANCH: str = "deployment"
    GIT_STRICT_MAIN_LOCK: bool = False
    MEMORY_MAX_CONTEXT_ITEMS: int = 6
    MEMORY_MAX_CONTEXT_CHARS: int = 1800
    GENESIS_FILE_READ_MAX_CHARS: int | None = None
    GENESIS_ALLOW_VISUAL_TERMINAL_COMMANDS: bool = True
    DOCS_USERNAME: str | None = None
    DOCS_PASSWORD: str | None = None
    KEEP_ALIVE_ENABLED: bool = False
    KEEP_ALIVE_URL: str | None = None
    KEEP_ALIVE_INTERVAL_MINUTES: int = 13

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def genesis_mode(self) -> str:
        mode = (self.GENESIS_MODE or "local").strip().lower()
        return mode if mode in {"local", "cloud"} else "local"

    @property
    def effective_file_read_max_chars(self) -> int:
        """Límite adaptativo de caracteres para read_local_file según proveedor LLM."""
        if (
            self.GENESIS_FILE_READ_MAX_CHARS is not None
            and int(self.GENESIS_FILE_READ_MAX_CHARS) > 0
        ):
            return min(int(self.GENESIS_FILE_READ_MAX_CHARS), 100_000)
        provider = (self.LLM_PROVIDER or "groq").strip().lower()
        if provider == "groq":
            return 4500
        return 35000

    @property
    def github_mcp_profile(self) -> str:
        profile = (self.GITHUB_MCP_PROFILE or "strict").strip().lower()
        return profile if profile in {"strict", "full"} else "strict"

    @property
    def cors_origins_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.CORS_ORIGINS.split(",")
            if origin.strip()
        ]

    @property
    def gemini_model_chain(self) -> list[str]:
        raw_items = [self.GEMINI_MODEL, *self.GEMINI_FALLBACK_MODELS.split(",")]
        chain: list[str] = []
        seen: set[str] = set()
        for item in raw_items:
            cleaned = item.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                chain.append(cleaned)
        return chain

    @property
    def groq_model_chain(self) -> list[str]:
        raw_items = [self.GROQ_MODEL, *self.GROQ_FALLBACK_MODELS.split(",")]
        chain: list[str] = []
        seen: set[str] = set()
        for item in raw_items:
            cleaned = item.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                chain.append(cleaned)
        return chain

    @property
    def wake_words_list(self) -> list[str]:
        return [
            word.strip()
            for word in self.WAKE_WORDS.split(",")
            if word.strip()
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
