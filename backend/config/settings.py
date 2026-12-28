"""Application settings and path constants loaded from environment variables."""

import ipaddress
from pathlib import Path
from typing import Optional

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Paths:
    """Repository-relative data and template paths."""

    BASE_DIR = Path(__file__).parent.parent
    DATA_DIR = BASE_DIR / "data"
    PROCESSED_DIR = DATA_DIR / "processed"
    DRUG_DB_PATH = DATA_DIR / "drug_db" / "medex_URL.json"
    RAW_DATA_DIR = DATA_DIR / "raw"
    FAISS_INDEX_PATH = DATA_DIR / "vector_index.faiss"
    DOCUMENTS_METADATA_PATH = DATA_DIR / "documents_metadata.json"
    TEMPLATES_DIR = BASE_DIR / "templates"


class Defaults:
    """Shared default values referenced across settings and schemas."""

    EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
    VECTOR_SEARCH_TOP_K = 5
    MAX_MEDICATIONS = 10
    API_PORT = 8000
    LOG_LEVEL = "INFO"
    LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    JINA_BASE_URL = "https://r.jina.ai/"
    REQUEST_TIMEOUT = 30


class Settings(BaseSettings):
    """Non-LLM application configuration (LLM settings live in ``src.models.llm_config``)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    ncbi_email: Optional[str] = None
    ncbi_api_key: Optional[SecretStr] = None
    jina_api_key: Optional[SecretStr] = None

    max_medications: int = Field(default=Defaults.MAX_MEDICATIONS)
    api_port: int = Field(default=Defaults.API_PORT)
    log_level: str = Field(default=Defaults.LOG_LEVEL)
    log_format: str = Field(default=Defaults.LOG_FORMAT)

    embedding_model: str = Field(default=Defaults.EMBEDDING_MODEL)
    vector_search_top_k: int = Field(default=Defaults.VECTOR_SEARCH_TOP_K)

    jina_base_url: str = Field(default=Defaults.JINA_BASE_URL)
    request_timeout: int = Field(default=Defaults.REQUEST_TIMEOUT)

    cors_allow_origins: str = Field(default="http://localhost:3000")
    api_key: Optional[SecretStr] = Field(default=None)
    rate_limit_per_minute: int = Field(default=20, ge=1)
    trusted_proxies: str = Field(default="")
    advise_timeout_seconds: int = Field(default=120, ge=1)

    @field_validator("trusted_proxies")
    @classmethod
    def _validate_trusted_proxies(cls, value: str) -> str:
        """Fail at startup, not per request, when an entry is not an IP or CIDR."""
        for entry in value.split(","):
            if entry.strip():
                ipaddress.ip_network(entry.strip(), strict=False)
        return value


_settings: Optional[Settings] = None


def get_settings() -> Settings:
    """Return the shared Settings singleton."""
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings
