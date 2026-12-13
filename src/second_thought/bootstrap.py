"""Compose infrastructure for the delivery interfaces."""

import json
import sys
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from functools import cached_property
from hashlib import sha256
from importlib import import_module
from importlib.metadata import version
from os import getenv
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Literal, cast, override

from cryptography.hazmat.primitives.keywrap import InvalidUnwrap
from pydantic import AliasChoices, Field, SecretStr

from second_thought.application import dto
from second_thought.application.ports import Signer
from second_thought.application.ports.models import (
    BudgetGuard,
    ChatContext,
    ChatModel,
    ChatModelRequest,
    ChatModelResult,
    Embedder,
    EmbeddingBatch,
    EmbedPrefix,
)
from second_thought.application.ports.storage import (
    Clock,
    HybridSearchResult,
    JudgmentLog,
    KeyVault,
    SearchRequest,
)
from second_thought.application.ports.turns import RecordSnapshot
from second_thought.application.testing import FakeEngine
from second_thought.application.testing_fixtures import DEMO_NOW
from second_thought.application.use_cases.chat_turn import ChatTurn
from second_thought.application.use_cases.decide_action import DecideAction
from second_thought.application.use_cases.engine import Engine, ResourceNotFound
from second_thought.application.use_cases.forget import Forget, canonical_receipt
from second_thought.application.use_cases.ingest_event import IngestEvent
from second_thought.application.use_cases.leak_probe import LeakProbe
from second_thought.application.use_cases.ledger_engine import LedgerEngine, SimClock
from second_thought.application.use_cases.read_beliefs import ReadBeliefs
from second_thought.application.use_cases.resolve_evidence import ResolveEvidence
from second_thought.application.use_cases.run_eval import (
    AlwaysVerifyGate,
    EvalIngest,
    EvalMode,
    NaiveGate,
    NaiveTurn,
    Policy,
)
from second_thought.domain.model.registry import Registry
from second_thought.infrastructure.baseline.projection import SQLiteBaseline
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.crypto.demo_signer import DemoSigner
from second_thought.infrastructure.crypto.key_vault import (
    SQLiteKeyVault,
    rotate_master_key,
    session_master_key,
)
from second_thought.infrastructure.crypto.master_key import load_master_key
from second_thought.infrastructure.crypto.signing import ReceiptSigner, verify_signature
from second_thought.infrastructure.embeddings.cache import EmbeddingCache
from second_thought.infrastructure.embeddings.embedder import HashingEmbedder, OllamaEmbedder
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
    RECORDED_KEYS,
    RECORDING,
    SUPPLEMENTAL_KEYS,
    RecordCases,
    RecordingBudget,
    record_cases,
)
from second_thought.infrastructure.llm.replay import (
    ReplayFixtures,
    ReplayRecorder,
    export_recording,
    read_replay_keys,
)
from second_thought.infrastructure.llm.usage import ModelUsage
from second_thought.infrastructure.registry.loader import DEFAULT_REGISTRY_DIR, load_registry
from second_thought.infrastructure.registry.scenarios import (
    DEFAULT_SCENARIOS_DIR,
    ScenarioSet,
    load_scenarios,
)
from second_thought.infrastructure.retrieval.hybrid import SQLiteHybridSearch
from second_thought.infrastructure.session.budget import SessionBudget
from second_thought.infrastructure.session.judge import JudgeSignIn, JudgeThrottled
from second_thought.infrastructure.session.pool import (
    RateLimits,
    Session,
    SessionAdmission,
    SessionCapacity,
    SessionEnded,
    SessionPool,
    new_session_id,
)
from second_thought.infrastructure.session.template import copy_seed
from second_thought.infrastructure.sor.simulator import SQLiteRecordSimulator
from second_thought.infrastructure.sqlite.beliefs import SQLiteBeliefs
from second_thought.infrastructure.sqlite.budget import SQLiteBudget
from second_thought.infrastructure.sqlite.capabilities import check_sqlite
from second_thought.infrastructure.sqlite.database import SQLiteDatabase
from second_thought.infrastructure.sqlite.forgetting import SQLiteForgetting
from second_thought.infrastructure.sqlite.judgments import SQLiteJudgments
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger
from second_thought.infrastructure.sqlite.operations import SQLiteOperations
from second_thought.infrastructure.sqlite.retention import RetentionPolicy, load_purpose_retention

__all__ = [
    "EngineMode",
    "JudgeThrottled",
    "ModelAdapters",
    "Session",
    "SessionAdmission",
    "SessionCapacity",
    "SessionEnded",
    "build_model_adapters",
    "build_runtime",
    "check_sqlite",
    "new_session_id",
    "write_report",
]

_FIXTURES = Path("data/fixtures")

type EngineMode = Literal["fake", "real", "unconfigured"]


class _RuntimeSettings(Settings):
    public_demo: bool = False
    engine: EngineMode = "unconfigured"
    embed_probe: bool = True
    st_signing_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("SIGNING_KEY", "ST_SIGNING_KEY"),
    )
    new_master_key: SecretStr | None = None


def _runtime_settings() -> _RuntimeSettings:
    if getenv("SECOND_THOUGHT_DEMO") == "1":
        return _RuntimeSettings(_env_file=None)
    return _RuntimeSettings()


@dataclass
class Runtime:
    version: str
    llm_mode: dto.HealthLlmMode
    engine_mode: EngineMode
    engine_factory: Callable[[], Engine] | None
    embed_probe: OllamaEmbeddingProbe | None
    model_loop: ModelLoop | None = None
    sandbox: _PublicSandbox | None = None
    public_demo: bool = False
    _fake_reports: dict[str, dto.LeakProbeResponse] = field(default_factory=dict)

    @cached_property
    def engine(self) -> Engine | None:
        """The local CLI ledger or the development fake engine."""
        return self.engine_factory() if self.engine_factory is not None else None

    def engine_for_session(self, session_id: str) -> Engine:
        if self.sandbox is not None:
            return self.sandbox.pool.engine_for_session(session_id)
        if self.engine is None:
            raise ResourceNotFound("No engine configured")
        return self.engine

    def start(self) -> None:
        if self.sandbox is not None:
            self.sandbox.pool.start()

    def published_results(self) -> dto.EvalResultsResponse:
        return read_api_results()

    def published_calibration(self) -> dto.CalibrationResponse:
        series: list[dto.CalibrationSeries] = []
        with suppress(ResourceNotFound):
            series = read_calibration()
        return dto.CalibrationResponse(series=series, sources=[], synthetic=bool(series))

    def probe_report(
        self, engine: Engine, request: dto.LeakProbeRequest, *, run: bool = False
    ) -> dto.LeakProbeResponse:
        if isinstance(engine, _SandboxLedger):
            return engine.probe_report(request, run=run)
        if request.receipt_id is not None:
            receipt = engine.receipt(request.receipt_id)
            if isinstance(receipt, dto.ForgetReceipt) and receipt.subject == request.subject:
                return receipt.leak_probe
            raise ResourceNotFound("Forget receipt is unavailable for this subject")
        if run:
            self._fake_reports[request.subject] = engine.leak_probe(request)
        if (report := self._fake_reports.get(request.subject)) is not None:
            return report
        raise ResourceNotFound("No stored leak probe report for this subject")

    def forget_probe_report(self, receipt: dto.ForgetReceipt) -> None:
        if self.engine_mode == "fake":
            self._fake_reports[receipt.subject] = receipt.leak_probe

    def clear_fake_reports(self) -> None:
        self._fake_reports.clear()

    def reap_sessions(self) -> None:
        if self.sandbox is not None:
            self.sandbox.pool.reap()
            now = self.sandbox.now().timestamp()
            self.sandbox.rates.reap(now)
            if self.sandbox.judge_sign_in is not None:
                self.sandbox.judge_sign_in.reap(now)

    def close(self) -> None:
        if self.sandbox is not None:
            self.sandbox.pool.close()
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

    def ready(self) -> dto.ReadyResponse:
        if self.sandbox is None:
            return dto.ReadyResponse(
                ready=self.engine_mode != "unconfigured", engine=self.engine_mode
            )
        self.start()
        self.sandbox.probe()
        budget = self.sandbox.budget.daily_remaining(now=self.sandbox.now())
        mode = self.llm_mode
        if mode == "live" and (
            budget <= 0
            or self.sandbox.settings.llm_session_calls == 0
            or self.sandbox.settings.session_llm_budget_usd == 0
        ):
            mode = "replay"
        health = self.health
        return dto.ReadyResponse(
            ready=True,
            engine=self.engine_mode,
            ollama=self.embed_probe.health.status if self.embed_probe else "disabled",
            embedder=health.embedder,
            llm_mode=mode,
            daily_budget_remaining_usd=float(budget),
            active_sessions=self.sandbox.pool.active_count,
        )


@dataclass(frozen=True, slots=True)
class ModelAdapters:
    chat: ChatModel
    embedder: Embedder
    search: SQLiteHybridSearch
    judgments: JudgmentLog
    budget: BudgetGuard


@dataclass(frozen=True, slots=True)
class _ModelRuntime:
    settings: Settings
    loop: ModelLoop
    budget: BudgetGuard | None = None
    recorder: ReplayRecorder | None = None
    embed_probe: OllamaEmbeddingProbe | None = None
    fixtures: ReplayFixtures | None = None
    usage: ModelUsage | None = None
    embedder: Embedder | None = None
    plan_recording: bool = False


@dataclass(frozen=True, slots=True)
class _SessionChat(ChatModel):
    primary: ModelBoundary
    recorded: ModelBoundary
    budget: SessionBudget

    @override
    async def complete(self, request: ChatModelRequest, *, context: ChatContext) -> ChatModelResult:
        adapter = self.recorded if self.budget.recorded_only() else self.primary
        return await adapter.complete(request, context=context)


def build_model_adapters(  # noqa: PLR0913
    settings: Settings,
    database: SQLiteDatabase,
    registry: Registry,
    vault: SQLiteKeyVault,
    clock: Clock,
    *,
    budget: BudgetGuard | None = None,
    recorder: ReplayRecorder | None = None,
    fixtures: ReplayFixtures | None = None,
    usage: ModelUsage | None = None,
    embedder: Embedder | None = None,
) -> ModelAdapters:
    """Compose the S4 adapters for a session, sharing the runtime-wide spending ledger."""
    budget = budget or SQLiteBudget(
        SQLiteDatabase(settings.data_dir / "global.db"),
        daily_usd=settings.llm_daily_budget_usd,
        session_calls=settings.llm_session_calls,
    )
    judgments = SQLiteJudgments(database, vault)
    fixtures = fixtures or ReplayFixtures(_catalog_directory(_FIXTURES) / "replay")
    primary = ModelBoundary(
        settings,
        registry,
        fixtures,
        clock=clock,
        vault=vault,
        budget=budget,
        judgments=judgments,
        recorder=recorder,
        usage=usage,
    )
    chat: ChatModel = primary
    if isinstance(budget, SessionBudget) and _can_go_live(settings):
        recorded = ModelBoundary(
            settings.model_copy(update={"llm_mode": "replay", "replay_miss": "offline"}),
            registry,
            fixtures,
            clock=clock,
            vault=vault,
            budget=budget,
            judgments=judgments,
        )
        chat = _SessionChat(primary, recorded, budget)
    embedder = embedder or _embedder(settings)
    return ModelAdapters(
        chat,
        embedder,
        SQLiteHybridSearch(database, registry, vault, embedder, clock, live_restrictions=True),
        judgments,
        budget,
    )


def _embedder(settings: Settings) -> OllamaEmbedder:
    return OllamaEmbedder(
        settings.ollama_host,
        settings.embed_model,
        expected_dim=settings.embed_dim,
        cache=EmbeddingCache(_catalog_directory(_FIXTURES) / "embed_cache"),
        cache_model_id=settings.embed_cache_model_id,
        cache_only=settings.llm_mode != "live",
    )


def _can_go_live(settings: Settings) -> bool:
    return settings.llm_mode == "live" or (
        settings.llm_mode == "replay" and settings.replay_miss == "live"
    )


def _wall_now() -> datetime:
    return datetime.now(UTC)


def build_runtime(
    engine_mode: EngineMode | None = None, *, now: Callable[[], datetime] = _wall_now
) -> Runtime:
    settings = _runtime_settings()
    app_version = version("second-thought")
    mode = engine_mode or settings.engine
    if settings.fly_proxy_ingress and mode != "real":
        raise ValueError("Fly ingress requires the real session engine")
    engine_factory: Callable[[], Engine] | None = None
    llm_mode: dto.HealthLlmMode = settings.llm_mode
    loop = None
    sandbox = None
    embed_probe = (
        OllamaEmbeddingProbe(
            settings.ollama_host, settings.embed_model, expected_dimension=settings.embed_dim
        )
        if settings.embed_probe and mode == "real"
        else None
    )
    if mode == "fake":
        engine_factory = lambda: FakeEngine(  # noqa: E731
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
        # Public chat starts recorded-only even if the judge credentials or transport
        # are missing. Only a configured sandbox can add the live-on-miss adapter.
        chat_settings = settings
        if settings.public_demo:
            chat_settings = settings.model_copy(
                update={"llm_mode": "replay", "replay_miss": "offline"}
            )
            llm_mode = chat_settings.llm_mode
        models = _ModelRuntime(chat_settings, loop, embed_probe=embed_probe)
        sandbox = _PublicSandbox(settings, models, app_version, now)
        engine_factory = lambda: _ledger_engine(  # noqa: E731
            settings, _scenarios(), app_version, runtime=models
        )

    return Runtime(
        version=app_version,
        llm_mode=llm_mode,
        engine_mode=mode,
        engine_factory=engine_factory,
        embed_probe=embed_probe,
        model_loop=loop,
        sandbox=sandbox,
        public_demo=settings.public_demo,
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


@dataclass(frozen=True, slots=True)
class _Seed:
    master: bytes
    registry: Registry
    scenarios: ScenarioSet
    signer: Signer
    meta: dto.MetaResponse

    @property
    def key(self) -> bytes:
        # The empty namespace cannot be used as a session ID.
        return session_master_key(self.master, "")


class _SandboxLedger(LedgerEngine):
    def probe_report(self, request: dto.LeakProbeRequest, *, run: bool) -> dto.LeakProbeResponse:
        store = self._privacy.store
        if request.receipt_id is not None:
            receipt = store.receipt(request.receipt_id)
            if receipt is not None and receipt.subject == request.subject:
                return receipt.leak_probe
            raise ResourceNotFound("Forget receipt is unavailable for this subject")
        if run:
            report = self.leak_probe(request)
            head = store.previous_receipt()
            self._probe_reports[request.subject] = (head.id if head else None, report)
            return report
        head = store.previous_receipt()
        cached = self._probe_reports.get(request.subject)
        if cached is not None and cached[0] == (head.id if head else None):
            return cached[1]
        if receipt := store.latest_probe_receipt(request.subject):
            return receipt.leak_probe
        raise ResourceNotFound("No stored leak probe report for this subject")

    @cached_property
    def _probe_reports(self) -> dict[str, tuple[str | None, dto.LeakProbeResponse]]:
        return {}


class _PublicSandbox:
    def __init__(
        self,
        settings: _RuntimeSettings,
        models: _ModelRuntime,
        app_version: str,
        now: Callable[[], datetime],
    ) -> None:
        self.settings = settings
        self.now = now
        self.rates = RateLimits(settings)
        self.judge_sign_in = JudgeSignIn.configured(settings)
        self.pool = SessionPool(
            settings, self._prepare, self._create, self._session_budget, lambda: now().timestamp()
        )
        self._models = models
        self._version = app_version
        self._lock = Lock()
        self._budget: SQLiteBudget | None = None
        self._probe_started = False

    @property
    def budget(self) -> SQLiteBudget:
        with self._lock:
            if self._budget is None:
                self._budget = SQLiteBudget(
                    SQLiteDatabase(self.settings.data_dir / "global.db"),
                    daily_usd=self.settings.llm_daily_budget_usd,
                    session_calls=self.settings.llm_session_calls,
                    session_usd=self.settings.session_llm_budget_usd,
                )
            return self._budget

    def probe(self) -> None:
        with self._lock:
            if self._models.embed_probe is not None and not self._probe_started:
                self._models.embed_probe.start()
                self._probe_started = True

    def _session_budget(self, sid: str) -> SessionBudget:
        return SessionBudget(
            self.budget,
            sid,
            self.now,
            judge_available=self.judge_sign_in is not None,
            public_demo=self.settings.public_demo,
        )

    @cached_property
    def cookie_secret(self) -> bytes:
        secret = self.settings.session_secret
        if secret is not None:
            return secret.get_secret_value().encode()
        return load_master_key(None, Path("var/dev_session.key"), setting="SESSION_SECRET")

    @cached_property
    def signer(self) -> ReceiptSigner:
        return _receipt_signer(self.settings)

    @cached_property
    def _scenarios(self) -> ScenarioSet:
        return _scenarios()

    @cached_property
    def _registry(self) -> Registry:
        return load_registry(_catalog_directory(DEFAULT_REGISTRY_DIR))

    @cached_property
    def _initial_meta(self) -> dto.MetaResponse:
        settings = self.settings
        meta = _real_meta(
            settings,
            self._registry,
            self._scenarios.customers,
            settings.demo_now or DEMO_NOW,
            self._version,
            _suggestions(self._scenarios),
        )
        return meta.model_copy(update={"signing_key": self.signer.public_key})

    def initial_meta(self) -> dto.MetaResponse:
        settings = self._models.settings
        daily = self.budget.daily_remaining(now=self.now())
        paused = (
            self.judge_sign_in is None
            and _can_go_live(settings)
            and (
                daily <= 0
                or settings.llm_session_calls == 0
                or settings.session_llm_budget_usd == 0
            )
        )
        probe = self._models.embed_probe
        embedder = f"ollama:{probe.health.status}" if probe else _embedder(self.settings).model_id
        if self.judge_sign_in is not None:
            settings = settings.model_copy(update={"llm_mode": "replay", "replay_miss": "offline"})
        return _with_model_meta(
            self._initial_meta, settings, embedder=embedder, daily=daily, paused=paused
        )

    @cached_property
    def _seed(self) -> _Seed:
        return _Seed(
            _master_key(self.settings),
            self._registry,
            self._scenarios,
            self.signer,
            self._initial_meta,
        )

    def _prepare(self, path: Path) -> None:
        seed = self._seed
        now = seed.meta.now
        engine = _assemble_ledger(
            path,
            now,
            seed.scenarios.customers,
            seed.registry,
            master_key=seed.key,
            meta=seed.meta,
            signer=seed.signer,
            records=_records(seed.scenarios),
        )
        engine.import_events(seed.scenarios.imports)
        database = SQLiteDatabase(path, initialize=False)
        vault = SQLiteKeyVault(database, seed.key)
        replay = self.settings.model_copy(update={"llm_mode": "replay", "replay_miss": "offline"})
        index = SQLiteHybridSearch(
            database, seed.registry, vault, _embedder(replay), SimClock(now), live_restrictions=True
        )
        self._models.loop.run(index.refresh())

    def _create(self, template: Path, path: Path, budget: SessionBudget) -> LedgerEngine:
        seed = self._seed
        key = session_master_key(seed.master, budget.sid)
        copy_seed(template, path, seed.key, key)
        settings = self._models.settings
        if budget.judge_available:
            # Always try fixtures first. _SessionChat selects the miss policy per call.
            settings = settings.model_copy(update={"llm_mode": "replay", "replay_miss": "live"})
        return _assemble_ledger(
            path,
            seed.meta.now,
            seed.scenarios.customers,
            seed.registry,
            master_key=key,
            meta=seed.meta,
            signer=seed.signer,
            runtime=_ModelRuntime(
                settings,
                self._models.loop,
                budget,
                embed_probe=self._models.embed_probe,
                embedder=_embedder(self.settings),
            ),
            seeded=True,
        )


def _records(scenarios: ScenarioSet) -> list[RecordSnapshot]:
    return [
        RecordSnapshot(seed.record, seed.observed_at, seed.effective_at)
        for seed in scenarios.sor_records
    ]


def _master_key(settings: _RuntimeSettings, *, recorder: ReplayRecorder | None = None) -> bytes:
    configured = settings.st_master_key
    return load_master_key(
        configured.get_secret_value() if configured is not None else None,
        settings.data_dir / "dev_master.key"
        if recorder is not None
        else Path("var/dev_master.key"),
    )


def _ledger_engine(
    settings: _RuntimeSettings,
    scenarios: ScenarioSet,
    app_version: str,
    *,
    runtime: _ModelRuntime | None = None,
) -> LedgerEngine:
    registry = load_registry(_catalog_directory(DEFAULT_REGISTRY_DIR))
    master_key = _master_key(settings, recorder=runtime.recorder if runtime else None)
    now = settings.demo_now or DEMO_NOW
    signer = _receipt_signer(settings)
    return _assemble_ledger(
        settings.data_dir / "sessions" / "default.st.db",
        now,
        scenarios.customers,
        registry,
        master_key=master_key,
        signer=signer,
        meta=_real_meta(
            settings, registry, scenarios.customers, now, app_version, _suggestions(scenarios)
        ),
        runtime=runtime,
        records=_records(scenarios),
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


def _with_model_meta(
    base: dto.MetaResponse, settings: Settings, *, embedder: str, daily: Decimal, paused: bool
) -> dto.MetaResponse:
    mode = "replay" if paused else settings.llm_mode
    return base.model_copy(
        update={
            "llm_mode": mode,
            "replay_miss": (
                ("offline" if paused else settings.replay_miss) if mode == "replay" else None
            ),
            "embedder": embedder,
            "daily_budget_remaining_usd": float(daily),
            "live_model_paused": paused,
        }
    )


def _session_privacy_meta(
    base: dto.MetaResponse,
    database: SQLiteDatabase,
    privacy: SQLiteForgetting,
    beliefs: ReadBeliefs,
) -> dto.MetaResponse:
    with database.snapshot():
        customers = [
            beliefs.display_customer(customer, privacy.revoked(customer.id))
            for customer in base.customers
        ]
        suggestions = [
            row
            for row in base.suggestions
            if not privacy.erased_payload(
                dto.EventRequest(subject=row.subject, channel=row.channel, text=row.text)
            )
        ]
    return base.model_copy(update={"customers": customers, "suggestions": suggestions})


def build_eval_engine(  # noqa: PLR0913
    path: Path,
    now: datetime,
    customers: Sequence[dto.Customer],
    registry: Registry,
    *,
    policy: Policy,
    fixture_id: str,
    runtime: _ModelRuntime | None = None,
) -> LedgerEngine:
    # A reproducible public fixture key stabilizes value-derived projection IDs.
    # Benchmark databases contain only synthetic data and are disposable.
    key = sha256(f"second-thought/eval/fixture/{fixture_id}".encode()).digest()
    settings = runtime.settings if runtime is not None else Settings(llm_mode="offline")
    meta = _real_meta(settings, registry, customers, now, version("second-thought"), [])
    return _assemble_ledger(
        path, now, customers, registry, master_key=key, meta=meta, policy=policy, runtime=runtime
    )


def _build_record_simulator(
    database: SQLiteDatabase, vault: KeyVault, records: Sequence[RecordSnapshot]
) -> SQLiteRecordSimulator:
    simulator = SQLiteRecordSimulator(database, vault)
    if records:
        with database.transaction():
            if not simulator.list():
                for record in records:
                    simulator.upsert(record)
    return simulator


def _assemble_ledger(  # noqa: PLR0913, PLR0915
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
    signer: Signer | None = None,
    seeded: bool = False,
) -> LedgerEngine:
    database = SQLiteDatabase(path, initialize=not seeded)
    vault = SQLiteKeyVault(database, master_key)
    store = SQLiteLedger(database, vault)
    clock = SimClock(now)
    operations = SQLiteOperations(database, store, vault, registry, clock)
    baseline_db = SQLiteDatabase(path.with_suffix(".baseline.db"), initialize=not seeded)
    baseline_vault = SQLiteKeyVault(baseline_db, master_key)
    baseline = SQLiteBaseline(baseline_db, baseline_vault)
    baseline_operations = SQLiteOperations(
        baseline_db,
        SQLiteLedger(baseline_db, baseline_vault),
        baseline_vault,
        registry,
        clock,
        receipt_source=operations,
    )
    if not seeded:
        baseline.backfill(database, store)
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
            fixtures=runtime.fixtures,
            usage=runtime.usage,
            embedder=runtime.embedder,
        )
    search = (
        adapters.search
        if adapters is not None
        else SQLiteHybridSearch(
            database, registry, vault, HashingEmbedder(), clock, live_restrictions=True
        )
    )
    own_eval = runtime is not None and runtime.usage is not None
    use_search = policy is None or own_eval
    projection = SQLiteBeliefs(
        database,
        store,
        registry,
        operations,
        baseline,
        refresh_search=search.refresh_local if use_search else None,
    )
    privacy = SQLiteForgetting(database, store, vault, registry, projection, operations)
    privacy.attach_indexes(search, baseline)
    privacy.attach_retention(
        RetentionPolicy(
            registry,
            load_purpose_retention(_catalog_directory(DEFAULT_REGISTRY_DIR) / "retention.yaml")
            if policy is None
            else None,
        )
    )
    if not seeded:
        projection.rebuild(clock.now())
        if use_search:
            search.refresh_local()
    offline = OfflineRules(registry)
    if (
        runtime is not None
        and adapters is not None
        and (runtime.settings.llm_mode != "offline" or runtime.plan_recording)
    ):
        models = EngineModels(
            adapters.chat,
            runtime.loop,
            offline,
            registry=registry,
            projection=projection,
            clock=clock,
            evidence=ModelEvidence(privacy),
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
        privacy=privacy,
    )
    simulator = _build_record_simulator(database, vault, records)
    beliefs = ReadBeliefs(projection, clock, registry, database, customers, privacy=privacy)
    resolve = ResolveEvidence(ingest, beliefs, operations, simulator, registry, clock, database)
    gate_type = {"naive": NaiveGate, "always-verify": AlwaysVerifyGate}.get(
        policy or "", DecideAction
    )
    turn_type = NaiveTurn if policy == "naive" else ChatTurn

    def search_turn(request: SearchRequest, attributes: tuple[str, ...]) -> HybridSearchResult:
        if adapters is None or runtime is None:
            return search.search_current(request, attributes)

        def embed(texts: Sequence[str], prefix: EmbedPrefix) -> EmbeddingBatch:
            return runtime.loop.run(adapters.embedder.embed_batch(texts, prefix=prefix))

        return search.search_current(request, attributes, embed=embed)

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
        search=search_turn if use_search else None,
        baseline_operations=baseline_operations,
        save_baseline_receipt=baseline_operations.save_baseline_receipt,
        baseline_uow=baseline_db,
    )
    forget = Forget(privacy, beliefs, clock, signer or DemoSigner(), registry)

    def runtime_meta(base: dto.MetaResponse) -> dto.MetaResponse:
        base = _session_privacy_meta(base, database, privacy, beliefs)
        if runtime is None or adapters is None:
            return base
        embedder = adapters.embedder.model_id
        if runtime.embed_probe is not None:
            embedder = f"ollama:{runtime.embed_probe.health.status}"
        budget = adapters.budget
        settings = runtime.settings
        if isinstance(budget, SessionBudget):
            daily = budget.daily_remaining()
            paused = _can_go_live(settings) and budget.paused()
            if budget.judge_available and not budget.is_judge:
                settings = settings.model_copy(update={"replay_miss": "offline"})
        else:
            daily = budget.remaining("default", now=base.now)
            paused = False
        return _with_model_meta(base, settings, embedder=embedder, daily=daily, paused=paused)

    engine_type = _SandboxLedger if seeded else LedgerEngine
    engine = engine_type(
        ingest,
        clock,
        beliefs,
        turns,
        resolve,
        operations,
        meta.model_copy(update={"signing_key": forget.signing_key()}),
        privacy=forget,
        read_receipt_transcript=lambda receipt_id: operations.receipt(
            receipt_id, include_transcript=True
        ),
        read_baseline_receipt=lambda receipt_id, transcript: baseline_operations.receipt(
            receipt_id, include_transcript=transcript
        ),
        search=search if policy is None else None,
        eval_results=read_api_results if policy is None else None,
        eval_calibration=read_calibration if policy is None else None,
        runtime_meta=runtime_meta,
        retire_event=projection.retire_event if policy is not None else None,
        judgment_log=adapters.judgments
        if adapters is not None
        else SQLiteJudgments(database, vault),
    )
    if not own_eval:
        forget.attach_probes(
            LeakProbe(
                privacy,
                engine.probe_turn,
                registry,
                models.reveals if models else None,
            )
        )
    forget.expire()
    return engine


def run_evaluation(  # noqa: PLR0913
    split: Split,
    policies: Sequence[Policy],
    *,
    smoke: bool,
    final_run: bool,
    mode: EvalMode,
    budget_usd: Decimal | None,
    dry_run: bool,
    verify: bool,
    hash_embeddings: bool = False,
) -> int:
    # The frozen suite and its runner are checkout assets, outside the installed package.
    if not Path("eval/runner.py").is_file():
        raise ResourceNotFound("Run evaluation from a Second Thought checkout")
    sys.path.insert(0, str(Path.cwd()))
    try:
        run = cast("Callable[..., int]", import_module("eval.runner").run_cli)
        return run(
            split,
            policies,
            smoke=smoke,
            final_run=final_run,
            mode=mode,
            budget_usd=budget_usd,
            dry_run=dry_run,
            verify=verify,
            hash_embeddings=hash_embeddings,
        )
    finally:
        sys.path.pop(0)


def seed_ledger() -> dto.BatchEventResponse:
    scenarios = _scenarios()
    engine = _ledger_engine(_runtime_settings(), scenarios, version("second-thought"))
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


def record_replay(budget_usd: Decimal, *, dry_run: bool = False) -> int:
    """Record only synthetic inputs against the authenticated loopback daemon."""
    if not budget_usd.is_finite() or budget_usd <= 0:
        raise ValueError("Recording requires a positive finite budget")
    scenarios = _scenarios()
    app_version = version("second-thought")
    cases = RecordCases.model_validate_json(CASES.read_bytes())
    RECORDING.parent.mkdir(parents=True, exist_ok=True)
    loop = ModelLoop()
    recorder = ReplayRecorder()
    usage = ModelUsage() if dry_run else None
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
                settings = _RuntimeSettings(
                    llm_mode="offline" if dry_run else "live",
                    llm_endpoint="local_daemon",
                    ollama_api_key=None,
                    data_dir=root / str(index),
                    demo_now=scenarios.demo_now,
                )
                engine = _ledger_engine(
                    settings,
                    scenarios,
                    app_version,
                    runtime=_ModelRuntime(
                        settings,
                        loop,
                        budget=budget,
                        recorder=None if dry_run else recorder,
                        usage=usage,
                        plan_recording=dry_run,
                        embedder=HashingEmbedder()
                        if dry_run
                        else OllamaEmbedder(
                            settings.ollama_host,
                            settings.embed_model,
                            expected_dim=settings.embed_dim,
                            cache=EmbeddingCache(_FIXTURES / "embed_cache"),
                            cache_model_id=settings.embed_cache_model_id,
                            record_cache=True,
                            strict=True,
                        ),
                    ),
                )
                engine.import_events(scenarios.imports)
                engines.append(engine)
            record_cases(scenarios, engines, cases)
        finally:
            loop.close()
    if dry_run:
        assert usage is not None  # noqa: S101
        print(json.dumps(usage.summary(), sort_keys=True))
        return 0
    print(
        f"Live calls {recorder.calls} | input tokens {recorder.input_tokens} | "
        f"output tokens {recorder.output_tokens} | estimated cost ${recorder.cost:.6f}"
    )
    count = recorder.save(RECORDING)
    print(f"Recorded {count} unique scenario inputs.")
    return 0


def export_replay() -> int:
    count = export_recording(
        RECORDING,
        _FIXTURES / "replay",
        manifest=_FIXTURES / RECORDED_KEYS,
        retain=read_replay_keys(_FIXTURES / SUPPLEMENTAL_KEYS),
    )
    print(f"Exported {count} replay fixtures.")
    return 0


def _receipt_signer(settings: _RuntimeSettings) -> ReceiptSigner:
    secret = settings.st_signing_key
    return ReceiptSigner(
        secret.get_secret_value() if secret is not None else None, Path("var/dev_signing.key")
    )


def verify_receipt_file(path: Path) -> bool:
    receipt = dto.ForgetReceipt.model_validate_json(path.read_bytes())
    return verify_signature(receipt.signer, canonical_receipt(receipt), receipt.signature)


def rotate_session_master_key() -> int:
    settings = _RuntimeSettings()
    path = settings.data_dir / "sessions" / "default.st.db"
    if not path.is_file():
        raise ValueError("The session database is unavailable")
    if settings.new_master_key is None:
        raise ValueError("Set NEW_MASTER_KEY to the replacement base64 master key")
    new = load_master_key(
        settings.new_master_key.get_secret_value(),
        Path("var/dev_master.key"),
        setting="NEW_MASTER_KEY",
    )
    old = load_master_key(
        settings.st_master_key.get_secret_value() if settings.st_master_key is not None else None,
        Path("var/dev_master.key"),
    )
    try:
        return rotate_master_key(SQLiteDatabase(path), path.with_suffix(".baseline.db"), old, new)
    except InvalidUnwrap:
        raise ValueError("The current master key does not open the session keys") from None
