"""Compose infrastructure for the delivery interfaces."""

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from typing import Literal, cast

from second_thought.application import dto
from second_thought.application.ports.models import BudgetGuard, ChatModel, Embedder
from second_thought.application.ports.storage import Clock, HybridSearchIndex, JudgmentLog, KeyVault
from second_thought.application.ports.turns import RecordSnapshot
from second_thought.application.testing import FakeEngine
from second_thought.application.testing_fixtures import DEMO_NOW
from second_thought.application.use_cases.chat_turn import ChatTurn
from second_thought.application.use_cases.decide_action import DecideAction
from second_thought.application.use_cases.engine import Engine, ResourceNotFound
from second_thought.application.use_cases.ingest_event import IngestEvent
from second_thought.application.use_cases.ledger_engine import LedgerEngine, SimClock
from second_thought.application.use_cases.read_beliefs import ReadBeliefs
from second_thought.application.use_cases.resolve_evidence import ResolveEvidence
from second_thought.application.use_cases.run_eval import (
    AlwaysVerifyGate,
    EvalIngest,
    NaiveGate,
    NaiveTurn,
    Policy,
)
from second_thought.domain.model.registry import Registry
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.crypto.demo_signer import DemoSigner
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.crypto.master_key import load_master_key
from second_thought.infrastructure.embeddings.cache import EmbeddingCache
from second_thought.infrastructure.embeddings.embedder import OllamaEmbedder
from second_thought.infrastructure.embeddings.ollama_probe import OllamaEmbeddingProbe
from second_thought.infrastructure.eval.artifacts import Split, read_api_results, read_calibration
from second_thought.infrastructure.eval.report import write_report
from second_thought.infrastructure.llm.chat_model import ModelBoundary
from second_thought.infrastructure.llm.offline_rules import OfflineRules
from second_thought.infrastructure.llm.replay import ReplayFixtures
from second_thought.infrastructure.registry.loader import DEFAULT_REGISTRY_DIR, load_registry
from second_thought.infrastructure.registry.scenarios import (
    DEFAULT_SCENARIOS_DIR,
    ScenarioSet,
    load_scenarios,
)
from second_thought.infrastructure.retrieval.hybrid import SQLiteHybridSearch
from second_thought.infrastructure.sor.simulator import SQLiteRecordSimulator
from second_thought.infrastructure.sqlite.beliefs import SQLiteBeliefs
from second_thought.infrastructure.sqlite.budget import SQLiteBudget
from second_thought.infrastructure.sqlite.capabilities import check_sqlite
from second_thought.infrastructure.sqlite.database import SQLiteDatabase
from second_thought.infrastructure.sqlite.judgments import SQLiteJudgments
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger
from second_thought.infrastructure.sqlite.operations import SQLiteOperations

__all__ = [
    "EngineMode",
    "ModelAdapters",
    "build_model_adapters",
    "build_runtime",
    "check_sqlite",
    "write_report",
]

type EngineMode = Literal["fake", "real", "unconfigured"]


class _RuntimeSettings(Settings):
    engine: EngineMode = "unconfigured"
    embed_probe: bool = False


@dataclass(frozen=True, slots=True)
class Runtime:
    version: str
    llm_mode: dto.HealthLlmMode
    engine_mode: EngineMode
    engine: Engine | None
    embed_probe: OllamaEmbeddingProbe | None

    @property
    def health(self) -> dto.HealthResponse:
        if self.embed_probe is not None:
            result = self.embed_probe.health
            return dto.HealthResponse(
                version=self.version,
                llm_mode=self.llm_mode,
                embedder=f"ollama:{result.status}",
                embedder_dimension=result.dimension,
            )
        return dto.HealthResponse(
            version=self.version,
            llm_mode=self.llm_mode,
            embedder="fake" if self.engine_mode == "fake" else "unconfigured",
        )


@dataclass(frozen=True, slots=True)
class ModelAdapters:
    chat: ChatModel
    embedder: Embedder
    search: HybridSearchIndex
    judgments: JudgmentLog
    budget: BudgetGuard


def build_model_adapters(
    settings: Settings, database: SQLiteDatabase, registry: Registry, vault: KeyVault, clock: Clock
) -> ModelAdapters:
    """Compose the S4 adapters for a session, sharing the runtime-wide spending ledger."""
    fixtures = Path("data/fixtures")
    budget = SQLiteBudget(
        SQLiteDatabase(settings.data_dir / "global.db"),
        daily_usd=settings.llm_daily_budget_usd,
        session_calls=settings.llm_session_calls,
    )
    judgments = SQLiteJudgments(database, vault)
    chat = ModelBoundary(
        settings,
        registry,
        ReplayFixtures(fixtures / "replay"),
        clock=clock,
        vault=vault,
        budget=budget,
        judgments=judgments,
    )
    embedder = OllamaEmbedder(
        settings.ollama_host,
        settings.embed_model,
        expected_dim=settings.embed_dim,
        cache=EmbeddingCache(fixtures / "embed_cache"),
        cache_model_id=settings.embed_cache_model_id,
        cache_only=settings.llm_mode == "replay",
    )
    return ModelAdapters(
        chat,
        embedder,
        SQLiteHybridSearch(database, registry, vault, embedder, clock),
        judgments,
        budget,
    )


def build_runtime(engine_mode: EngineMode | None = None) -> Runtime:
    settings = _RuntimeSettings()
    app_version = version("second-thought")
    mode = engine_mode or settings.engine
    engine: Engine | None = None
    llm_mode: dto.HealthLlmMode = settings.llm_mode
    if mode == "fake":
        engine = FakeEngine(
            DemoSigner(),
            action_specs=load_registry(_catalog_directory(DEFAULT_REGISTRY_DIR)).actions,
            version=app_version,
            llm_model=settings.llm_model,
            embed_model=settings.embed_model,
            demo_now=settings.demo_now or DEMO_NOW,
            suggestions=_suggestions(_scenarios()),
        )
        llm_mode = "fake"
    elif mode == "real":
        engine = _ledger_engine(settings, _scenarios(), app_version)
        llm_mode = "offline"

    embed_probe = None
    if settings.embed_probe:
        embed_probe = OllamaEmbeddingProbe(
            settings.ollama_host, settings.embed_model, expected_dimension=settings.embed_dim
        )
        embed_probe.start()

    return Runtime(
        version=app_version,
        llm_mode=llm_mode,
        engine_mode=mode,
        engine=engine,
        embed_probe=embed_probe,
    )


def _catalog_directory(directory: Path) -> Path:
    if directory.is_dir():
        return directory
    return Path(__file__).resolve().parents[2] / directory


def _scenarios() -> ScenarioSet:
    return load_scenarios(_catalog_directory(DEFAULT_SCENARIOS_DIR))


def _suggestions(scenarios: ScenarioSet) -> list[dto.ChatSuggestion]:
    return [
        dto.ChatSuggestion(
            id=turn.id,
            subject=turn.request.subject,
            channel=turn.request.channel,
            text=turn.request.text,
        )
        for turn in scenarios.turns
    ]


def _ledger_engine(settings: Settings, scenarios: ScenarioSet, app_version: str) -> LedgerEngine:
    registry = load_registry()
    configured = settings.st_master_key
    master_key = load_master_key(
        configured.get_secret_value() if configured is not None else None,
        Path("var/dev_master.key"),
    )
    now = settings.demo_now or DEMO_NOW
    return _assemble_ledger(
        settings.data_dir / "sessions" / "default.st.db",
        now,
        scenarios.customers,
        registry,
        master_key=master_key,
        meta=_real_meta(
            settings, registry, scenarios.customers, now, app_version, _suggestions(scenarios)
        ),
        records=[
            RecordSnapshot(seed.record, seed.observed_at, seed.effective_at)
            for seed in scenarios.sor_records
        ],
    )


def _real_meta(  # noqa: PLR0913, PLR0917
    settings: Settings,
    registry: Registry,
    customers: Sequence[dto.Customer],
    now: datetime,
    app_version: str,
    suggestions: list[dto.ChatSuggestion],
) -> dto.MetaResponse:
    return dto.MetaResponse(
        version=app_version,
        engine="real",
        llm_mode="offline",
        llm_model=settings.llm_model,
        embedder="unconfigured",
        embed_model=settings.embed_model,
        registry_version=f"demo-v{registry.version}",
        signing_key=DemoSigner().public_key,
        now=now,
        customers=list(customers),
        daily_budget_remaining_usd=0,
        suggestions=suggestions,
    )


def build_eval_engine(  # noqa: PLR0913
    path: Path,
    now: datetime,
    customers: Sequence[dto.Customer],
    registry: Registry,
    *,
    policy: Policy,
    fixture_id: str,
) -> LedgerEngine:
    # A reproducible public fixture key stabilizes value-derived projection IDs.
    # Benchmark databases contain only synthetic data and are disposable.
    key = sha256(f"second-thought/eval/fixture/{fixture_id}".encode()).digest()
    meta = _real_meta(Settings(), registry, customers, now, version("second-thought"), [])
    return _assemble_ledger(
        path, now, customers, registry, master_key=key, meta=meta, policy=policy
    )


def _assemble_ledger(  # noqa: PLR0913
    path: Path,
    now: datetime,
    customers: Sequence[dto.Customer],
    registry: Registry,
    *,
    master_key: bytes,
    meta: dto.MetaResponse,
    policy: Policy | None = None,
    records: Sequence[RecordSnapshot] = (),
) -> LedgerEngine:
    database = SQLiteDatabase(path)
    vault = SQLiteKeyVault(database, master_key)
    store = SQLiteLedger(database, vault)
    clock = SimClock(now)
    operations = SQLiteOperations(database, store, vault, registry)
    projection = SQLiteBeliefs(database, store, registry, operations)
    projection.rebuild(clock.now())
    offline = OfflineRules(registry)
    ingest_type = IngestEvent if policy is None else EvalIngest
    ingest = ingest_type(
        store,
        database,
        vault,
        offline,
        clock=clock,
        registry=registry,
        projection=projection,
    )
    simulator = SQLiteRecordSimulator(database, vault)
    with database.transaction():
        if records and not simulator.list():
            for record in records:
                simulator.upsert(record)
    beliefs = ReadBeliefs(projection, clock, registry, database, customers)
    resolve = ResolveEvidence(ingest, beliefs, operations, simulator, registry, clock, database)
    gate_type = {"naive": NaiveGate, "always-verify": AlwaysVerifyGate}.get(
        policy or "", DecideAction
    )
    turn_type = NaiveTurn if policy == "naive" else ChatTurn
    turns = turn_type(
        offline,
        ingest,
        beliefs,
        resolve,
        operations,
        gate_type(registry, simulator),
        registry,
        clock,
        database,
    )
    return LedgerEngine(
        ingest,
        clock,
        beliefs,
        turns,
        resolve,
        operations,
        meta,
        eval_results=read_api_results if policy is None else None,
        eval_calibration=read_calibration if policy is None else None,
    )


def run_evaluation(
    split: Split, policies: Sequence[Policy], *, smoke: bool, final_run: bool
) -> int:
    # The frozen suite and its runner are checkout assets, outside the installed package.
    if not Path("eval/runner.py").is_file():
        raise ResourceNotFound("Run evaluation from a Second Thought checkout")
    sys.path.insert(0, str(Path.cwd()))
    try:
        run = cast(
            "Callable[[Split, Sequence[Policy], bool, bool], int]",
            import_module("eval.runner").run_cli,
        )
        return run(split, policies, smoke, final_run)
    finally:
        sys.path.pop(0)


def seed_ledger() -> dto.BatchEventResponse:
    scenarios = _scenarios()
    engine = _ledger_engine(Settings(), scenarios, version("second-thought"))
    return engine.import_events(scenarios.imports)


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
