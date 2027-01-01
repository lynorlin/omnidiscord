"""Application configuration loaded via Pydantic Settings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _parse_int_set(value: str | list[int] | set[int] | None) -> set[int]:
    if value is None:
        return set()
    if isinstance(value, (list, set, tuple)):
        return {int(v) for v in value}
    cleaned = [part.strip() for part in str(value).split(",") if part.strip()]
    return {int(part) for part in cleaned}


class Settings(BaseSettings):
    """Runtime settings for OmniDiscord Bot."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Discord credentials
    discord_token: SecretStr = Field(default=SecretStr(""))
    discord_client_id: str = Field(default="")
    bot_owner_ids: str = Field(default="")
    default_prefix: str = Field(default="!")

    # Database
    database_url: str = Field(default="sqlite+aiosqlite:///data/bot.db")

    # AI Provider (auto_free rotates across configured free providers automatically!)
    ai_provider: Literal[
        "auto_free", "ollama", "groq", "gemini", "sambanova", "nvidia", "openrouter", "openai", "anthropic", "none"
    ] = "auto_free"
    ai_model: str = Field(default="")
    gemini_api_key: SecretStr = Field(default=SecretStr(""))
    groq_api_key: SecretStr = Field(default=SecretStr(""))
    sambanova_api_key: SecretStr = Field(default=SecretStr(""))
    nvidia_api_key: SecretStr = Field(default=SecretStr(""))
    openrouter_api_key: SecretStr = Field(default=SecretStr(""))
    openai_api_key: SecretStr = Field(default=SecretStr(""))
    anthropic_api_key: SecretStr = Field(default=SecretStr(""))
    ollama_base_url: str = Field(default="http://127.0.0.1:11434/v1")
    ollama_model: str = Field(default="llama3.2")

    # Security & AI budget guardrails
    ai_access_mode: Literal["all_members", "owner_only", "trusted_roles", "channel_scoped"] = "all_members"
    ai_allowed_channel_ids: str = Field(default="")
    ai_allow_dms: bool = False
    ai_daily_token_cap: int = Field(default=500_000, ge=0)
    ai_daily_budget_usd: float = Field(default=2.50, ge=0.0)
    ai_public_rate_limit_per_min: int = Field(default=10, ge=1)
    ai_public_daily_limit_per_user: int = Field(default=80, ge=1)
    ai_max_public_input_chars: int = Field(default=600, ge=50, le=4000)
    ai_max_public_output_tokens: int = Field(default=400, ge=50, le=2000)

    # Persona & Speech
    default_persona_preset: Literal[
        "chaos_demon", "natural", "chill", "mirror", "professional", "custom"
    ] = "chaos_demon"
    default_profanity_mode: Literal["clean", "casual_slang", "unfiltered_vibe"] = "clean"
    tts_default_voice: str = Field(default="en-US-BrianMultilingualNeural")
    whisper_mode: Literal["off", "auto", "groq", "local", "openai"] = "auto"

    # Local Dashboard
    dashboard_enabled: bool = False
    dashboard_host: str = Field(default="127.0.0.1")
    dashboard_port: int = Field(default=8080, ge=1, le=65535)
    dashboard_admin_token: SecretStr = Field(default=SecretStr("change-me-to-a-long-random-secret"))

    @field_validator("default_prefix")
    @classmethod
    def validate_prefix(cls, value: str) -> str:
        stripped = value.strip()
        return stripped or "!"

    @property
    def owner_id_set(self) -> set[int]:
        return _parse_int_set(self.bot_owner_ids)

    @property
    def allowed_ai_channel_set(self) -> set[int]:
        return _parse_int_set(self.ai_allowed_channel_ids)

    def loaded_secrets(self) -> list[str]:
        """Return non-empty secret strings (including comma-separated multi-keys) for redaction."""
        raw_values = [
            self.discord_token.get_secret_value(),
            self.gemini_api_key.get_secret_value(),
            self.groq_api_key.get_secret_value(),
            self.sambanova_api_key.get_secret_value(),
            self.nvidia_api_key.get_secret_value(),
            self.openrouter_api_key.get_secret_value(),
            self.openai_api_key.get_secret_value(),
            self.anthropic_api_key.get_secret_value(),
            self.dashboard_admin_token.get_secret_value(),
        ]
        ignored = {"your_discord_bot_token_here", "change-me-to-a-long-random-secret"}
        secrets_list: list[str] = []
        for raw in raw_values:
            for part in raw.split(","):
                s = part.strip()
                if s and s not in ignored and len(s) >= 8:
                    secrets_list.append(s)
        return secrets_list

    def ensure_runtime_dirs(self) -> None:
        for folder in ("data", "logs", "transcripts", "backups"):
            Path(folder).mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
