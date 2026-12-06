"""Compose infrastructure for the delivery interfaces."""

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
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
from second_thought.infrastructure.llm.engine_models import EngineModels
from second_thought.infrastructure.llm.evidence import ModelEvidence
from second_thought.infrastructure.llm.loop import ModelLoop
from second_thought.infrastructure.llm.offline_rules import OfflineRules
from second_thought.infrastructure.llm.postchecks import Postchecks
from second_thought.infrastructure.llm.recording import (
    CASES,
    RECORD_GROUPS,
    RECORDING,
    RecordCases,
    RecordingBudget,
    record_cases,
)
from second_thought.infrastructure.llm.replay import (
    ReplayFixtures,
    ReplayRecorder,
    export_recording,
)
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

_FIXTURES = Path("data/fixtures")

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
    model_loop: ModelLoop | None = None

    def close(self) -> None:
        if self.model_loop is not None:
            self.model_loop.close()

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


@dataclass(frozen=True, slots=True)
class _ModelRuntime:
    settings: Settings
    loop: ModelLoop
    budget: BudgetGuard | None = None
    recorder: ReplayRecorder | None = None
    embed_probe: OllamaEmbeddingProbe | None = None


def build_model_adapters(  # noqa: PLR0913
    settings: Settings,
    database: SQLiteDatabase,
    registry: Registry,
    vault: KeyVault,
    clock: Clock,
    *,
    budget: BudgetGuard | None = None,
    recorder: ReplayRecorder | None = None,
) -> ModelAdapters:
    """Compose the S4 adapters for a session, sharing the runtime-wide spending ledger."""
    budget = budget or SQLiteBudget(
        SQLiteDatabase(settings.data_dir / "global.db"),
        daily_usd=settings.llm_daily_budget_usd,
        session_calls=settings.llm_session_calls,
    )
    judgments = SQLiteJudgments(database, vault)
    chat = ModelBoundary(
        settings,
        registry,
        ReplayFixtures(_FIXTURES / "replay"),
        clock=clock,
        vault=vault,
        budget=budget,
        judgments=judgments,
        recorder=recorder,
    )
    embedder = OllamaEmbedder(
        settings.ollama_host,
        settings.embed_model,
        expected_dim=settings.embed_dim,
        cache=EmbeddingCache(_FIXTURES / "embed_cache"),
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
    loop = None
    embed_probe = (
        OllamaEmbeddingProbe(
            settings.ollama_host, settings.embed_model, expected_dimension=settings.embed_dim
        )
        if settings.embed_probe
        else None
    )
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
        loop = ModelLoop()
        engine = _ledger_engine(
            settings,
            _scenarios(),
            app_version,
            runtime=_ModelRuntime(settings, loop, embed_probe=embed_probe),
        )

    if embed_probe is not None:
        embed_probe.start()

    return Runtime(
        version=app_version,
        llm_mode=llm_mode,
        engine_mode=mode,
        engine=engine,
        embed_probe=embed_probe,
        model_loop=loop,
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


def _ledger_engine(
    settings: Settings,
    scenarios: ScenarioSet,
    app_version: str,
    *,
    runtime: _ModelRuntime | None = None,
) -> LedgerEngine:
    registry = load_registry(_catalog_directory(DEFAULT_REGISTRY_DIR))
    configured = settings.st_master_key
    master_key = load_master_key(
        configured.get_secret_value() if configured is not None else None,
        settings.data_dir / "dev_master.key"
        if runtime is not None and runtime.recorder is not None
        else Path("var/dev_master.key"),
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
        runtime=runtime,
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
    settings = Settings(llm_mode="offline", replay_miss="error")
    meta = _real_meta(settings, registry, customers, now, version("second-thought"), [])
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
    runtime: _ModelRuntime | None = None,
) -> LedgerEngine:
    database = SQLiteDatabase(path)
    vault = SQLiteKeyVault(database, master_key)
    store = SQLiteLedger(database, vault)
    clock = SimClock(now)
    operations = SQLiteOperations(database, store, vault, registry)
    projection = SQLiteBeliefs(database, store, registry, operations)
    projection.rebuild(clock.now())
    offline = OfflineRules(registry)
    adapters = None
    models = None
    if runtime is not None:
        adapters = build_model_adapters(
            runtime.settings,
            database,
            registry,
            vault,
            clock,
            budget=runtime.budget,
            recorder=runtime.recorder,
        )
        if runtime.settings.llm_mode != "offline":
            models = EngineModels(
                adapters.chat,
                runtime.loop,
                offline,
                registry=registry,
                projection=projection,
                clock=clock,
                evidence=ModelEvidence(database, store, operations, registry, vault),
                checks=Postchecks(registry, vault),
            )
    ingest_type = IngestEvent if policy is None else EvalIngest
    ingest = ingest_type(
        store,
        database,
        vault,
        offline,
        clock=clock,
        registry=registry,
        projection=projection,
        models=models,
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
        models=models,
    )

    def runtime_meta(base: dto.MetaResponse) -> dto.MetaResponse:
        if runtime is None or adapters is None:
            return base
        embedder = adapters.embedder.model_id
        if runtime.embed_probe is not None:
            embedder = f"ollama:{runtime.embed_probe.health.status}"
        return base.model_copy(
            update={
                "llm_mode": runtime.settings.llm_mode,
                "embedder": embedder,
                "daily_budget_remaining_usd": float(
                    adapters.budget.remaining("default", now=base.now)
                ),
            }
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
        runtime_meta=runtime_meta if adapters is not None else None,
        judgment_log=adapters.judgments if adapters is not None else None,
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


def record_replay(budget_usd: Decimal) -> int:
    """Record only synthetic inputs against the authenticated loopback daemon."""
    if not budget_usd.is_finite() or budget_usd <= 0:
        raise ValueError("Recording requires a positive finite budget")
    scenarios = _scenarios()
    app_version = version("second-thought")
    cases = RecordCases.model_validate_json(CASES.read_bytes())
    RECORDING.parent.mkdir(parents=True, exist_ok=True)
    loop = ModelLoop()
    recorder = ReplayRecorder()
    with TemporaryDirectory(dir=RECORDING.parent) as directory:
        root = Path(directory)
        budget = RecordingBudget(
            SQLiteBudget(
                SQLiteDatabase(root / "global.db"), daily_usd=budget_usd, session_calls=240
            ),
            scenarios.demo_now,
        )
        engines = []
        try:
            for index in range(RECORD_GROUPS):
                settings = Settings(
                    llm_mode="live",
                    llm_endpoint="local_daemon",
                    ollama_api_key=None,
                    data_dir=root / str(index),
                    demo_now=scenarios.demo_now,
                )
                engine = _ledger_engine(
                    settings,
                    scenarios,
                    app_version,
                    runtime=_ModelRuntime(settings, loop, budget=budget, recorder=recorder),
                )
                engine.import_events(scenarios.imports)
                engines.append(engine)
            rows = [row for row in record_cases(scenarios, engines, cases) if row.mode == "live"]
        finally:
            loop.close()
    print(
        f"Live calls {len(rows)} | input tokens {sum(row.input_tokens for row in rows)} | "
        f"output tokens {sum(row.output_tokens for row in rows)} | "
        f"estimated cost ${sum(row.cost_usd for row in rows):.6f}"
    )
    count = recorder.save(RECORDING)
    print(f"Recorded {count} unique scenario inputs.")
    return 0


def export_replay() -> int:
    count = export_recording(
        RECORDING, _FIXTURES / "replay", manifest=_FIXTURES / "recorded_keys.json"
    )
    print(f"Exported {count} replay fixtures.")
    return 0
