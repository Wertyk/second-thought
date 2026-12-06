"""Compose infrastructure for the delivery interfaces."""

from dataclasses import dataclass
from importlib.metadata import version
from typing import Literal

from second_thought.application import dto
from second_thought.application.testing import FakeEngine
from second_thought.application.testing_fixtures import DEMO_NOW
from second_thought.application.use_cases.engine import Engine
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.crypto.demo_signer import DemoSigner
from second_thought.infrastructure.sqlite.capabilities import check_sqlite

__all__ = ["EngineMode", "build_runtime", "check_sqlite"]

type EngineMode = Literal["fake", "unconfigured"]


class _RuntimeSettings(Settings):
    engine: EngineMode = "unconfigured"


@dataclass(frozen=True, slots=True)
class Runtime:
    health: dto.HealthResponse
    engine: Engine | None


def build_runtime(engine_mode: EngineMode | None = None) -> Runtime:
    settings = _RuntimeSettings()
    app_version = version("second-thought")
    if (engine_mode or settings.engine) == "fake":
        engine = FakeEngine(
            DemoSigner(),
            version=app_version,
            llm_model=settings.llm_model,
            embed_model=settings.embed_model,
            demo_now=settings.demo_now or DEMO_NOW,
        )
        return Runtime(
            health=dto.HealthResponse(version=app_version, llm_mode="fake", embedder="fake"),
            engine=engine,
        )
    return Runtime(
        health=dto.HealthResponse(
            version=app_version, llm_mode=settings.llm_mode, embedder="unconfigured"
        ),
        engine=None,
    )
