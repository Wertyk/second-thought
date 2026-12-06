"""Environment settings for the composition root."""

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, NonNegativeInt, PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    llm_mode: Literal["live", "replay", "offline"] = "offline"
    replay_miss: Literal["offline", "live", "error"] = "offline"
    llm_endpoint: Literal["local_daemon", "direct"] = "local_daemon"
    ollama_api_key: SecretStr | None = None
    llm_url: str = "https://ollama.com/api/chat"
    llm_model: str = "deepseek-v4.1-flash:1017"
    llm_model_judge: str | None = None
    llm_input_usd_per_million_tokens: Annotated[Decimal, Field(ge=0)] = Decimal("0.30")
    llm_output_usd_per_million_tokens: Annotated[Decimal, Field(ge=0)] = Decimal("1.20")
    ollama_host: str = "http://127.0.0.1:11434"
    embed_model: str = "nomic-embed-text:v1.5"
    embed_dim: PositiveInt = 768
    embed_cache_model_id: str | None = None
    data_dir: Path = Path("var/data")
    demo_now: datetime | None = None
    st_master_key: SecretStr | None = None
    st_signing_key: SecretStr | None = None
    session_secret: SecretStr | None = None
    llm_daily_budget_usd: Annotated[Decimal, Field(ge=0)] = Field(
        default=Decimal("0"),
        validation_alias=AliasChoices("llm_daily_budget_usd", "daily_llm_budget_usd"),
    )
    llm_session_calls: NonNegativeInt = 40
    session_llm_budget_usd: Decimal = Decimal("0")
    max_sessions: int = 10
    session_ttl_minutes: int = 30
