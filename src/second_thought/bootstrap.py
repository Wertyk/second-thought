"""Compose infrastructure for the delivery interfaces."""

from dataclasses import dataclass
from importlib.metadata import version

from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.sqlite.capabilities import check_sqlite

__all__ = ["HealthStatus", "build_health_status", "check_sqlite"]


@dataclass(frozen=True, slots=True)
class HealthStatus:
    version: str
    llm_mode: str
    embedder: str


def build_health_status() -> HealthStatus:
    settings = Settings()
    return HealthStatus(
        version=version("second-thought"),
        llm_mode=settings.llm_mode,
        embedder="unconfigured",
    )
