from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, read from environment variables (or a local .env file)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://app:app@localhost:5432/service_model"

    # Turns incident text into vectors for the similar-incidents search. Changing
    # it means re-embedding (and a migration if the dimension changes).
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"

    # Minimum text similarity for a past incident to support a suggestion. Set
    # from hand-written queries (see tests/test_similarity_quality.py and the
    # README); specific to the embedding model.
    similarity_threshold: float = 0.40

    # Optional LLM that verifies the matches and writes the suggested resolution.
    # Any OpenAI-compatible chat completions API (Groq by default; xAI, OpenAI,
    # a local Ollama...). The model must support structured (JSON schema) output.
    # Without a key, the suggestion is the recorded resolution itself.
    llm_api_key: str | None = None
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_model: str = "openai/gpt-oss-120b"
    llm_timeout_seconds: float = 5.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
