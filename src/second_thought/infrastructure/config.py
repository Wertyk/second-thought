"""Environment settings for the composition root."""

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import AliasChoices, Field, NonNegativeInt, PositiveInt, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    llm_mode: Literal["live", "replay", "offline"] = "replay"
    replay_miss: Literal["offline", "live", "error"] = "offline"
    llm_endpoint: Literal["local_daemon", "direct"] = "local_daemon"
    ollama_api_key: SecretStr | None = None
    judge_login: str = Field(default="", repr=False, exclude=True)
    judge_password: SecretStr | None = Field(default=None, repr=False, exclude=True)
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
    session_cookie_secure: bool = False
    fly_proxy_ingress: bool = False
    llm_daily_budget_usd: Annotated[Decimal, Field(ge=0)] = Field(
        default=Decimal("0"),
        validation_alias=AliasChoices("llm_daily_budget_usd", "daily_llm_budget_usd"),
    )
    llm_session_calls: NonNegativeInt = 40
    session_llm_budget_usd: Annotated[Decimal, Field(ge=0)] = Decimal("0.10")
    session_cap: PositiveInt = 150
    session_ttl_minutes: PositiveInt = 120
    session_recent_seconds: PositiveInt = 180
    session_admission_per_ip: PositiveInt = 8
    rate_window_seconds: PositiveInt = 600
    chat_rate_per_session: PositiveInt = 20
    chat_rate_per_ip: PositiveInt = 20
    write_rate_per_session: PositiveInt = 60
    write_rate_per_ip: PositiveInt = 60
    max_message_chars: PositiveInt = 1000

    @model_validator(mode="after")
    def resolve_replay_policy(self) -> Self:
        """Default to keyless replay, with live misses when a key and budget are configured."""
        if (
            "replay_miss" not in self.model_fields_set
            and bool(self.ollama_api_key)
            and self.llm_daily_budget_usd > 0
        ):
            self.replay_miss = "live"
        return self
