"""Environment settings for the composition root."""

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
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
    ollama_api_key: SecretStr | None = None
    llm_url: str = "https://ollama.com/api/chat"
    llm_model: str = "deepseek-v4.1-flash"
    ollama_host: str = "http://127.0.0.1:11434"
    embed_model: str = "nomic-embed-text:v1.5"
    data_dir: Path = Path("data")
    demo_now: datetime | None = None
    st_master_key: SecretStr | None = None
    st_signing_key: SecretStr | None = None
    session_secret: SecretStr | None = None
    daily_llm_budget_usd: Decimal = Decimal("0")
    session_llm_budget_usd: Decimal = Decimal("0")
    max_sessions: int = 10
    session_ttl_minutes: int = 30
