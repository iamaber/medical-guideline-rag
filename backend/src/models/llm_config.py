"""LLM provider settings loaded from environment variables and ``.env``."""

from enum import Enum
from typing import Optional

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

GROQ_FALLBACK_MODEL = "openai/gpt-oss-120b"


class LLMProvider(str, Enum):
    GROQ = "groq"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"
    ZAI = "zai"
    OLLAMA = "ollama"
    AZURE = "azure"
    DEEPSEEK = "deepseek"


class LLMSettings(BaseSettings):
    """Multi-provider LLM configuration with unified or provider-specific API keys."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    llm_provider: LLMProvider = Field(default=LLMProvider.GROQ)
    llm_model: str = Field(default="qwen/qwen3.8-27b")
    llm_api_key: Optional[SecretStr] = Field(default=None)

    groq_api_key: Optional[SecretStr] = Field(default=None)
    openai_api_key: Optional[SecretStr] = Field(default=None)
    anthropic_api_key: Optional[SecretStr] = Field(default=None)
    google_api_key: Optional[SecretStr] = Field(default=None)
    gemini_api_key: Optional[SecretStr] = Field(default=None)
    zai_api_key: Optional[SecretStr] = Field(default=None)
    deepseek_api_key: Optional[SecretStr] = Field(default=None)
    azure_openai_api_key: Optional[SecretStr] = Field(default=None)
    azure_openai_endpoint: Optional[str] = Field(default=None)
    azure_openai_api_version: str = Field(default="2024-02-01")
    ollama_base_url: str = Field(default="http://localhost:11434/v1")

    llm_temperature: float = Field(default=0.3, ge=0.0, le=2.0)
    llm_max_tokens: int = Field(default=1600, ge=1)
    llm_top_p: float = Field(default=0.8, ge=0.0, le=1.0)
    groq_reasoning_effort: str = Field(default="none")
    llm_fallback_model: Optional[str] = Field(default=None)
    groq_fallback_reasoning_effort: str = Field(default="low")

    @property
    def effective_fallback_model(self) -> Optional[str]:
        if self.llm_fallback_model is not None:
            return self.llm_fallback_model or None
        return GROQ_FALLBACK_MODEL if self.llm_provider == LLMProvider.GROQ else None

    def get_api_key_for_provider(self, provider: Optional[LLMProvider] = None) -> Optional[str]:
        """Return ``LLM_API_KEY`` if non-blank, else the provider-specific key."""
        provider = provider or self.llm_provider

        if self.llm_api_key:
            unified_value = self.llm_api_key.get_secret_value().strip()
            if unified_value:
                return unified_value

        key_map = {
            LLMProvider.GROQ: self.groq_api_key,
            LLMProvider.OPENAI: self.openai_api_key,
            LLMProvider.ANTHROPIC: self.anthropic_api_key,
            LLMProvider.GOOGLE: self.google_api_key or self.gemini_api_key,
            LLMProvider.ZAI: self.zai_api_key,
            LLMProvider.DEEPSEEK: self.deepseek_api_key,
            LLMProvider.AZURE: self.azure_openai_api_key,
            LLMProvider.OLLAMA: None,
        }
        secret = key_map.get(provider)
        if not secret:
            return None
        return secret.get_secret_value().strip() or None
