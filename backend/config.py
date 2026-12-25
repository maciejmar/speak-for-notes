from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # API Keys
    openai_api_key: str = Field("", repr=False)
    groq_api_key: str = Field("", repr=False)
    mistral_api_key: str = Field("", repr=False)
    assemblyai_api_key: str = Field("", repr=False)

    # LLM – który dostawca jest główny; drugi służy jako fallback
    llm_primary: Literal["openai", "ollama"] = "openai"

    # OpenAI (FALLBACK_MODEL – stara nazwa zmiennej, nadal akceptowana)
    openai_model: str = Field(
        "gpt-6-luna", validation_alias=AliasChoices("openai_model", "fallback_model")
    )
    openai_timeout: float = 20.0

    # Ollama
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"
    # Po ilu sekundach odpowiedzi z Ollamy przełączyć się na drugiego dostawcę
    ollama_timeout: float = 20.0

    # Qdrant
    qdrant_host: str = "localhost"
    qdrant_port: int = 6333
    qdrant_collection: str = "notebook_notes"

    # Server
    host: str = "0.0.0.0"
    port: int = 8000

    # Models
    whisper_model: str = "gpt-transcribe"
    embedding_model: str = "text-embedding-3-small"
    embedding_size: int = 1536

    # Storage
    data_dir: Path = Path("data")

    @property
    def user_dir(self) -> Path:
        from backend.tenant import user_id
        return self.data_dir / 'users' / user_id()

    @property
    def notes_file(self) -> Path:
        return self.user_dir / "notes.json"

    @property
    def calendar_file(self) -> Path:
        return self.user_dir / "calendar.json"

    @property
    def costs_file(self) -> Path:
        return self.user_dir / "costs.json"


settings = Settings()
