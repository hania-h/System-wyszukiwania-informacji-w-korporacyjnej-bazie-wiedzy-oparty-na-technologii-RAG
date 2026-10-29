from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @model_validator(mode="before")
    @classmethod
    def _tolerant_env(cls, values: dict) -> dict:
        """'true   ' -> 'true'; pusta wartość (np. `RERANK_FAST_MIN_SCORE=`) -> wartość domyślna."""
        out = {}
        for key, value in values.items():
            if isinstance(value, str):
                value = value.split(" #", 1)[0].strip()     
                if not value:
                    continue
            elif value is None:
                continue
            out[key] = value
        return out

    # Infrastruktura 
    DATABASE_URL: str = "postgresql+asyncpg://rag:rag@db/rag"
    REDIS_URL: str = "redis://redis:6379/0"         
    DEBUG: bool = False
    DOCS_ENABLED: bool = True                        
    CORS_ORIGINS: list[str] = []
    PROMPTS_DIR: str = str(Path(__file__).resolve().parent.parent / "prompts")
    MAX_UPLOAD_MB: int = 50

    # Auth 
    JWT_SECRET_KEY: str = ""                         
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480
    MIN_PASSWORD_LENGTH: int = 8
    LOGIN_MAX_ATTEMPTS: int = 5
    LOGIN_WINDOW_SECONDS: int = 900

    # Ollama / embeddingi ---
    OLLAMA_URL: str = "http://ollama:11434"
    OLLAMA_KEEP_ALIVE: str = "30m"
    EMBED_MODEL: str = "bge-m3"
    EMBED_BATCH_SIZE: int = 32
    EMBED_TIMEOUT: float = 600

    # Odpowiedzi 
    LLM_PROVIDER: str = "ollama"                     #
    LLM_TIMEOUT: float = 180
    MAX_TOKENS: int = 1024
    TEMPERATURE: float = 0.1
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3.5-flash"
    GEMINI_THINKING_LEVEL: str = "low"
    ANTHROPIC_API_KEY: str = ""
    CLAUDE_MODEL: str = "claude-haiku-5-5"
    CLAUDE_EFFORT: str = "low"
    CLAUDE_MAX_TOKENS: int = 8000

    # Retrieval
    RAG_TOP_K: int = 3
    RETRIEVAL_TOP_K: int = 20
    RRF_K: int = 60
    RAG_MIN_SCORE: float = 0.3
    RERANK_TOP_K: int = 20
    RERANK: bool = True
    RERANK_PRECISE: bool = True
    RERANK_MODEL: str = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
    RERANK_PRECISE_MODEL: str = "BAAI/bge-reranker-v2-m3"
    RERANK_PRECISE_TOP: int = 5
    RERANK_PRECISE_MIN_SCORE: float = 0.05
    RERANK_FAST_MIN_SCORE: float = -4.0

    # Indeksowanie 
    CHUNK_SIZE: int = 350
    CHUNK_OVERLAP: int = 50
    MIN_CHUNK_WORDS: int = 20
    GENERATE_QUESTIONS: bool = True
    INDEXING_MODEL: str = "qwen2.5:7b"
    QUESTIONS_TIMEOUT: float = 300
    CONVERT_TIMEOUT: int = 180

    # Obrazy 
    VISION_SUGGEST: bool = False                     
    VISION_MODEL: str = "llava:7b"
    VISION_TIMEOUT: float = 120
    MIN_IMAGE_WIDTH: int = 100
    MIN_IMAGE_HEIGHT: int = 100
    VECTOR_DRAWING_THRESHOLD: int = 15
    PDF_RASTER_DPI: int = 150

    # Worker 
    TASK_MAX_RETRIES: int = 3
    TASK_RETRY_DELAY: int = 30                       
    TASK_VISIBILITY_TIMEOUT: int = 6 * 3600         

    @property
    def sync_database_url(self) -> str:
        return self.DATABASE_URL.replace("+asyncpg", "+psycopg2")


settings = Settings()


def load_prompt(name: str, fallback: str) -> str:
    path = Path(settings.PROMPTS_DIR) / name
    return path.read_text(encoding="utf-8").strip() if path.exists() else fallback
