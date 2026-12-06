"""Compose infrastructure for the delivery interfaces."""

from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Literal

from second_thought.application import dto
from second_thought.application.testing import FakeEngine
from second_thought.application.testing_fixtures import DEMO_NOW
from second_thought.application.use_cases.engine import Engine
from second_thought.application.use_cases.ingest_event import IngestEvent
from second_thought.application.use_cases.ledger_engine import LedgerEngine, SimClock
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.crypto.demo_signer import DemoSigner
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.crypto.master_key import load_master_key
from second_thought.infrastructure.llm.offline_rules import OfflineRules
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.registry.scenarios import load_scenarios
from second_thought.infrastructure.sqlite.capabilities import check_sqlite
from second_thought.infrastructure.sqlite.database import SQLiteDatabase
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger

__all__ = ["EngineMode", "build_runtime", "check_sqlite"]

type EngineMode = Literal["fake", "real", "unconfigured"]


class _RuntimeSettings(Settings):
    engine: EngineMode = "unconfigured"


@dataclass(frozen=True, slots=True)
class Runtime:
    health: dto.HealthResponse
    engine: Engine | None


def build_runtime(engine_mode: EngineMode | None = None) -> Runtime:
    settings = _RuntimeSettings()
    app_version = version("second-thought")
    mode = engine_mode or settings.engine
    if mode == "fake":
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
    if mode == "real":
        return Runtime(
            health=dto.HealthResponse(
                version=app_version, llm_mode="offline", embedder="unconfigured"
            ),
            engine=_ledger_engine(settings),
        )
    return Runtime(
        health=dto.HealthResponse(
            version=app_version, llm_mode=settings.llm_mode, embedder="unconfigured"
        ),
        engine=None,
    )


def _ledger_engine(settings: Settings) -> LedgerEngine:
    registry = load_registry()
    configured = settings.st_master_key
    master_key = load_master_key(
        configured.get_secret_value() if configured is not None else None,
        Path("var/dev_master.key"),
    )
    database = SQLiteDatabase(settings.data_dir / "sessions" / "default.st.db")
    vault = SQLiteKeyVault(database, master_key)
    store = SQLiteLedger(database, vault)
    clock = SimClock(settings.demo_now or DEMO_NOW)
    ingest = IngestEvent(
        store, database, vault, OfflineRules(registry), clock=clock, registry=registry
    )
    return LedgerEngine(ingest, clock)


def seed_ledger() -> dto.BatchEventResponse:
    scenarios = load_scenarios()
    engine = _ledger_engine(Settings())
    return engine.ingest_batch(dto.BatchEventRequest(events=list(scenarios.events)))


def run_llm_smoke() -> int:
    # Keep the optional smoke runner off the health and selfcheck import paths.
    import sys  # noqa: PLC0415

    from pydantic import ValidationError  # noqa: PLC0415

    from second_thought.infrastructure.llm.ollama_chat import OllamaChatError  # noqa: PLC0415
    from second_thought.infrastructure.llm.smoke import run_smoke  # noqa: PLC0415

    try:
        return run_smoke(Settings())
    except ValidationError:
        print("LLM smoke failed: invalid settings.", file=sys.stderr)
    except OllamaChatError as error:
        print(f"LLM smoke failed: {error}", file=sys.stderr)
    except OSError:
        print("LLM smoke failed: could not write var/llm-smoke.json.", file=sys.stderr)
    return 1
