"""LLM provider configuration models.

This module provides configuration classes for multi-provider LLM support.
Users can select their provider, model, and API key through environment variables.

Supported providers:
- Groq (Qwen 3.8 27B, default)
- OpenAI (GPT-4, GPT-4o, etc.)
- Anthropic (Claude 3.5, Claude 3, etc.)
- Google (Gemini 2.0, Gemini Pro, etc.)
- z.ai (GLM-4.7, etc.)
- Ollama (local models)
- Azure OpenAI
- DeepSeek

Configuration is simple:
    LLM_PROVIDER=provider_name
    LLM_MODEL=model_name
    LLM_API_KEY=your_api_key_here

No need for provider-specific keys anymore.
"""

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

GROQ_FALLBACK_MODEL = "openai/gpt-oss-120b"


class LLMProvider(str, Enum):
    """Supported LLM providers."""

    GROQ = "groq"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"
    ZAI = "zai"
    OLLAMA = "ollama"
    AZURE = "azure"
    DEEPSEEK = "deepseek"


class LLMSettings(BaseSettings):
    """LLM configuration loaded from environment variables.

    Simplified configuration - single API key for all providers.

    Example .env configuration:
        LLM_PROVIDER=groq
        LLM_MODEL=qwen/qwen3.8-27b
        GROQ_API_KEY=your_api_key_here
        GROQ_REASONING_EFFORT=none
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Provider selection
    llm_provider: LLMProvider = Field(default=LLMProvider.GROQ, description="LLM provider to use")
    llm_model: str = Field(
        default="qwen/qwen3.8-27b", description="Model name for the selected provider"
    )

    # Unified API Key (works for all providers)
    llm_api_key: Optional[SecretStr] = Field(
        default=None, description="API key for the selected LLM provider"
    )

    # Backward compatibility: legacy provider-specific keys (for migration)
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

    # Generation settings
    llm_temperature: float = Field(default=0.3, ge=0.0, le=2.0)
    llm_max_tokens: int = Field(default=1600, ge=1)
    llm_top_p: float = Field(default=0.8, ge=0.0, le=1.0)
    groq_reasoning_effort: str = Field(
        default="none", description="Groq reasoning effort; empty omits the parameter"
    )
    llm_fallback_model: Optional[str] = Field(
        default=None,
        description="Model tried once when the primary model is rate limited; empty disables",
    )
    groq_fallback_reasoning_effort: str = Field(
        default="low", description="Groq reasoning effort for the fallback model"
    )

    @property
    def effective_fallback_model(self) -> Optional[str]:
        if self.llm_fallback_model is not None:
            return self.llm_fallback_model or None
        return GROQ_FALLBACK_MODEL if self.llm_provider == LLMProvider.GROQ else None

    def get_api_key_for_provider(self, provider: Optional[LLMProvider] = None) -> Optional[str]:
        """Get API key for the specified or current provider.

        Priority order:
        1. Unified LLM_API_KEY (recommended)
        2. Provider-specific key (backward compatibility)

        Args:
            provider: The provider to get API key for. If None, uses the
                configured llm_provider.

        Returns:
            The API key string or None if not configured.
        """
        provider = provider or self.llm_provider

        # First, check unified API key
        if self.llm_api_key:
            unified_value = self.llm_api_key.get_secret_value().strip()
            if unified_value:
                return unified_value

        # Fallback to provider-specific keys for backward compatibility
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
        provider_value = secret.get_secret_value().strip()
        return provider_value or None


class MedicationAdviceOutput(BaseModel):
    """Structured output for medication advice from the LLM."""

    regimen_analysis: str = Field(description="Analysis of the medication regimen")
    therapeutic_indications: str = Field(description="Therapeutic indications and rationale")
    dosing_strategy: str = Field(description="Integrated dosing strategy and timing")
    safety_monitoring: str = Field(description="Safety monitoring protocol")
    drug_interactions: str = Field(description="Drug interaction management")
    dos_and_donts: str = Field(description="Do's and don'ts reference")
    lifestyle_considerations: str = Field(description="Lifestyle and dietary considerations")
