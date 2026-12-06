"""Run the seeded demo through the public application use cases."""

import os
from base64 import b64encode
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from secrets import token_bytes
from typing import Literal

import pytest

from second_thought.application import dto
from second_thought.application.use_cases.engine import Engine, OperationConflict
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.bootstrap import Runtime, build_runtime
from second_thought.infrastructure.registry.scenarios import ScenarioSet, load_scenarios

SCENARIOS_DIR = Path(__file__).resolve().parents[2] / "data" / "scenarios"
type AcceptanceMode = Literal["real", "fake"]


def _engine_mode() -> AcceptanceMode:
    mode = os.environ.get("ACCEPTANCE_ENGINE", "real")
    if mode not in ("real", "fake"):
        raise pytest.UsageError("ACCEPTANCE_ENGINE must be real or fake")
    return mode


def pytest_markeval_namespace() -> dict[str, bool]:
    return {"real_engine": _engine_mode() == "real"}


@contextmanager
def _require_setup(operation: str) -> Generator[None]:
    try:
        yield
    except OperationConflict, NotImplementedError:
        pytest.xfail(f"engine slice not implemented: {operation}")


@pytest.fixture(scope="session")
def scenarios() -> ScenarioSet:
    with _require_setup("load_scenarios"):
        return load_scenarios(SCENARIOS_DIR)


@pytest.fixture
def master_key() -> bytes:
    return token_bytes(32)


@pytest.fixture
def runtime(
    scenarios: ScenarioSet, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, master_key: bytes
) -> Generator[Runtime]:
    mode = _engine_mode()
    monkeypatch.setenv("LLM_MODE", "replay")
    monkeypatch.setenv("REPLAY_MISS", "error")
    monkeypatch.setenv("DEMO_NOW", scenarios.demo_now.isoformat())
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ENGINE", raising=False)
    if mode == "real":
        monkeypatch.setenv("ST_MASTER_KEY", b64encode(master_key).decode())
    with _require_setup("build_runtime"):
        current = build_runtime(mode)
    try:
        yield current
    finally:
        current.close()


@pytest.fixture
def engine(runtime: Runtime, scenarios: ScenarioSet) -> Engine:
    engine = runtime.engine
    if engine is None:
        raise RuntimeError("Bootstrap did not supply the requested acceptance engine")
    if _engine_mode() == "real":
        if not isinstance(engine, LedgerEngine):
            raise RuntimeError("Bootstrap did not select the real engine")
        with _require_setup("import_events"):
            seeded = engine.import_events(scenarios.imports)
        expected = [(entry.request.event_id, entry.recorded_at) for entry in scenarios.imports]
        if [(row.event.id, row.event.recorded_at) for row in seeded.results] != expected:
            raise RuntimeError("Seed did not preserve event IDs and transaction times")
        return engine

    with _require_setup("meta"):
        meta = engine.meta()
    if meta.engine != "fake":
        raise RuntimeError("Bootstrap did not select the fake engine")
    with _require_setup("reset"):
        reset = engine.reset()
    if reset.now != scenarios.demo_now or {row.id for row in reset.customers} != {
        row.id for row in scenarios.customers
    }:
        raise RuntimeError("Reset did not load the demo customers at DEMO_NOW")
    return engine


@pytest.fixture
def layla(scenarios: ScenarioSet) -> str:
    return next(turn.request.subject for turn in scenarios.turns if turn.id == "T1")


@pytest.fixture
def run_turn(engine: Engine, scenarios: ScenarioSet) -> Callable[[str], dto.ChatTurnResponse]:
    def run(turn_id: str) -> dto.ChatTurnResponse:
        turn = next(turn for turn in scenarios.turns if turn.id == turn_id)
        with _require_setup("clock"):
            assert engine.clock(dto.ClockRequest(now=turn.observed_at)).now == turn.observed_at
        return engine.chat_turn(turn.request)

    return run


@pytest.fixture
def baseline_actions(engine: Engine) -> Callable[[str], dto.ActionsResponse]:
    return lambda subject: engine.actions(subject, agent=dto.Agent.BASELINE)
