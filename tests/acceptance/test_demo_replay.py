"""Follow the runtime paths that have to work on a keyless judge's machine."""

from collections.abc import Callable, Iterator
from functools import partial
from hashlib import sha256
from pathlib import Path
from secrets import token_hex

import pytest
from fastapi.testclient import TestClient

from second_thought.application import dto
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.bootstrap import build_runtime
from second_thought.infrastructure.llm.prompts import PROMPTS
from second_thought.infrastructure.llm.recording import CASES, RecordCases
from second_thought.infrastructure.llm.replay import ReplayEntry, ReplayFixtures
from second_thought.infrastructure.registry.scenarios import ScenarioSet
from second_thought.interfaces.http.app import create_app

with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from scripts.demo_tour import Timeline, replay_problems, suggestion_request, walk_tour

pytestmark = pytest.mark.skipif("not real_engine", reason="requires the real replay boundary")
TIMELINE = Path("frontend/public/video/timeline.json")


@pytest.fixture
def replay_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scenarios: ScenarioSet
) -> None:
    monkeypatch.setenv("SECOND_THOUGHT_DEMO", "1")
    monkeypatch.setenv("LLM_MODE", "replay")
    monkeypatch.setenv("REPLAY_MISS", "offline")
    monkeypatch.setenv("DEMO_NOW", scenarios.demo_now.isoformat())
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:1")
    monkeypatch.setenv("EMBED_PROBE", "false")
    monkeypatch.setenv("SESSION_SECRET", token_hex(32))


@pytest.fixture
def replay_engine(replay_settings: None) -> Iterator[LedgerEngine]:
    runtime = build_runtime("real")
    try:
        assert isinstance(runtime.engine, LedgerEngine)
        yield runtime.engine
    finally:
        runtime.close()


def _second_thought(engine: LedgerEngine, request: dto.ChatTurnRequest) -> dto.TurnResult:
    result = engine.chat_turn(request).second_thought
    assert result is not None
    return result


def _forget(engine: LedgerEngine, request: dto.ChatTurnRequest) -> None:
    result = _second_thought(engine, request)
    assert result.forget_preview is not None
    receipt = engine.forget(request.subject, result.forget_preview.request).receipt
    assert receipt.leak_probe.total == 12


def _check_replay(problems: list[str]) -> None:
    assert not problems, "Missing or invalid demo replay data:\n" + "\n".join(sorted(set(problems)))


@pytest.mark.usefixtures("replay_settings")
def test_replay_covers_sandboxed_http_tour(caplog: pytest.LogCaptureFixture) -> None:
    timeline = Timeline.model_validate_json(TIMELINE.read_bytes())
    with TestClient(create_app(engine_mode="real")) as client:
        client.get("/api/meta").raise_for_status()
        visitor = client.cookies["st_sid"].partition(".")[0]
        walk_tour(client, timeline)
        assert client.cookies["st_sid"].partition(".")[0] == visitor
    _check_replay(replay_problems(caplog.messages))


def test_replay_covers_seeded_hero_and_spa_flows(
    replay_engine: LedgerEngine,
    scenarios: ScenarioSet,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = replay_engine
    lookups: list[str] = []
    get_fixture = ReplayFixtures.get

    def trace_lookup(fixtures: ReplayFixtures, key: str) -> ReplayEntry | None:
        lookups.append(key)
        return get_fixture(fixtures, key)

    monkeypatch.setattr(ReplayFixtures, "get", trace_lookup)
    problems: list[str] = []

    def cover(label: str, action: Callable[[], object], *, calls_model: bool = True) -> None:
        caplog.clear()
        before = len(lookups)
        action()
        problems.extend(f"{label}: {message}" for message in replay_problems(caplog.messages))
        if calls_model:
            assert len(lookups) > before, f"{label} did not reach the replay adapter"

    cover(
        "trusted scenario seed", lambda: engine.import_events(scenarios.imports), calls_model=False
    )
    assert not lookups, "Trusted seed import must extract evidence deterministically"

    turns = {row.id: row for row in scenarios.turns}
    for turn_id in ("T1", "T2", "OT1", "T3"):
        turn = turns[turn_id]
        engine.clock(dto.ClockRequest(now=turn.observed_at))
        if turn_id == "T3":
            cover("T3 and its 12 leak probes and judges", partial(_forget, engine, turn.request))
        else:
            cover(turn_id, partial(_second_thought, engine, turn.request))
    _check_replay(problems)


def test_replay_covers_timeline_chips_scope_and_typed_purposes(
    replay_engine: LedgerEngine,
    caplog: pytest.LogCaptureFixture,
    scenarios: ScenarioSet,
) -> None:
    engine = replay_engine
    engine.import_events(scenarios.imports)
    cases = RecordCases.model_validate_json(CASES.read_bytes())
    timeline = Timeline.model_validate_json(TIMELINE.read_bytes())
    meta = engine.meta()
    suggestions = {item.id: item for item in meta.suggestions}
    layla = suggestions["T1"].subject
    hassan = next(row.id for row in meta.customers if row.name == "Layla Hassan")
    problems: list[str] = []

    def cover(label: str, action: Callable[[], object]) -> None:
        caplog.clear()
        action()
        problems.extend(f"{label}: {message}" for message in replay_problems(caplog.messages))

    for index, question in enumerate(cases.scope_probes, 1):
        request = dto.ChatTurnRequest(
            subject=hassan, channel="whatsapp", text=question, agents=[dto.Agent.SECOND_THOUGHT]
        )
        cover(f"Hassan scope probe {index}", partial(_second_thought, engine, request))

    for label, text, purpose in (
        ("marketing order", cases.shipment_question, dto.Purpose.MARKETING),
        ("health recommendations", cases.health_recommendation, dto.Purpose.RECOMMENDATIONS),
    ):
        request = suggestion_request(suggestions["T1"]).model_copy(
            update={"text": text, "purpose": purpose}
        )
        cover(f"typed {label}", partial(_second_thought, engine, request))

    # Chat chips and typed turns with omitted or null purpose use the same
    # request as the tour. Verification precedes T3 in that sequence.
    tour_ids = timeline.turn_ids()
    for turn_id in (*tour_ids, *(key for key in suggestions if key not in tour_ids)):
        request = suggestion_request(suggestions[turn_id])
        if turn_id == "T3":
            cover("video T3 and its 12 leak probes and judges", partial(_forget, engine, request))
        else:
            cover(f"chip {turn_id}", partial(_second_thought, engine, request))
        if turn_id == "T2":
            engine.verify(
                dto.LookupTool.LOYALTY, dto.VerifyRequest(subject=layla, attribute="loyalty_tier")
            )
    _check_replay(problems)


def test_one_character_in_a_hero_message_breaks_replay_coverage(
    replay_engine: LedgerEngine,
    caplog: pytest.LogCaptureFixture,
    scenarios: ScenarioSet,
) -> None:
    engine = replay_engine
    engine.import_events(scenarios.imports)
    request = suggestion_request(
        next(item for item in engine.meta().suggestions if item.id == "T1")
    )
    changed = request.model_copy(update={"text": request.text + "!"})
    _second_thought(engine, changed)
    with pytest.raises(
        AssertionError, match=r"Replay fixture miss for understand_turn@v4 \([0-9a-f]{64}\)"
    ):
        _check_replay(replay_problems(caplog.messages))


def _check_prompt_instructions() -> None:
    manifest = Path("data/fixtures/prompt_instructions.sha256")
    expected = dict(line.split() for line in manifest.read_text(encoding="utf-8").splitlines())
    actual = {
        key: sha256(prompt.instructions.encode()).hexdigest() for key, prompt in PROMPTS.items()
    }
    changed = sorted(
        key for key in expected.keys() | actual.keys() if expected.get(key) != actual.get(key)
    )
    assert not changed, "Version and re-record these changed prompt instructions: " + ", ".join(
        changed
    )


def test_versioned_prompt_instructions_match_the_recording() -> None:
    _check_prompt_instructions()


def test_one_character_in_system_instructions_breaks_the_prompt_pin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prompt = PROMPTS["understand_turn@v4"]
    monkeypatch.setitem(vars(prompt), "instructions", prompt.instructions + "!")
    with pytest.raises(AssertionError, match="changed prompt instructions: understand_turn@v4"):
        _check_prompt_instructions()


@pytest.mark.usefixtures("test_dotenv")
def test_native_demo_ignores_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("LLM_MODE=offline\nEMBED_PROBE=true\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LLM_MODE", raising=False)
    monkeypatch.delenv("EMBED_PROBE", raising=False)
    monkeypatch.setenv("SECOND_THOUGHT_DEMO", "1")
    runtime = build_runtime("unconfigured")
    try:
        assert runtime.llm_mode == "replay"
        assert runtime.embed_probe is None
    finally:
        runtime.close()


def test_t2_requires_a_choice_between_default_silver_and_north_gold(
    replay_engine: LedgerEngine, scenarios: ScenarioSet
) -> None:
    engine = replay_engine
    engine.import_events(scenarios.imports)
    turn = next(turn for turn in scenarios.turns if turn.id == "T2")
    layla = turn.request.subject
    engine.clock(dto.ClockRequest(now=turn.observed_at))
    engine.verify(dto.LookupTool.LOYALTY, dto.VerifyRequest(subject=layla))
    engine.set_sor(
        dto.SoRRecord(
            tool=dto.LookupTool.LOYALTY,
            subject=layla,
            attribute="loyalty_tier",
            value="Gold",
            account_ref="north",
        )
    )
    engine.verify(dto.LookupTool.LOYALTY, dto.VerifyRequest(subject=layla, account_ref="north"))
    assert {
        (row.scope_ref, row.value)
        for row in engine.belief(layla, "loyalty_tier").candidates
        if row.state == dto.BeliefState.KNOWN
    } == {(None, "silver"), ("north", "gold")}

    assert "account_ref" not in turn.request.model_dump()
    before = engine.actions(layla)
    ambiguous = engine.chat_turn(turn.request).second_thought
    assert ambiguous is not None
    assert ambiguous.decision.kind == dto.DecisionKind.ASK
    assert ambiguous.decision.reason_code == "account_scope_required"
    assert ambiguous.scope_options == [None, "north"]
    assert not ambiguous.receipt.relied_on
    assert engine.actions(layla) == before

    for ref, tier, kind in (
        (None, "silver", "refund.standard"),
        ("north", "gold", "refund.instant_no_photo"),
    ):
        chosen = turn.request.model_copy(update={"account_ref": ref})
        assert chosen.model_dump()["account_ref"] == ref
        resolved = _second_thought(
            engine, dto.ChatTurnRequest.model_validate_json(chosen.model_dump_json())
        )
        assert resolved.decision.kind == dto.DecisionKind.ACT
        assert resolved.decision.action == kind
        (row,) = resolved.receipt.relied_on
        assert (row.scope_kind, row.scope_ref, row.value) == ("account", ref, tier)
        assert any(
            (action.kind, action.scope_kind, action.scope_ref) == (kind, "account", ref)
            for action in engine.actions(layla).actions
        )
