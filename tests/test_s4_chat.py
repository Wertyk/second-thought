import asyncio
import json
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from secrets import token_bytes

import httpx
import pytest
from pydantic import JsonValue, ValidationError

from second_thought.application import dto
from second_thought.application.ports.models import (
    ChatContext,
    ChatModelRequest,
    ProtectedValue,
    ReplayMiss,
)
from second_thought.application.ports.storage import LedgerEvent
from second_thought.application.use_cases.ledger_engine import SimClock
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.llm.chat_model import ModelBoundary
from second_thought.infrastructure.llm.jsonio import ModelOutputError, parse_output
from second_thought.infrastructure.llm.prompts import PROMPTS, models
from second_thought.infrastructure.llm.replay import ReplayFixtures, replay_key
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.sqlite.budget import SQLiteBudget
from second_thought.infrastructure.sqlite.database import SQLiteDatabase
from second_thought.infrastructure.sqlite.judgments import SQLiteJudgments
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger

_NOW = datetime.fromisoformat("2026-12-06T09:00:00+03:00")
_CONTEXT = ChatContext("internal-session-x", "internal-subject-x", ("internal-event-x",))
_NAME = "My name is Mira."
_VALID = (
    '{"claims":[{"attribute":"preferred_name","value":"Mira","evidence_quote":"My name is Mira"}]}'
)
type _Handler = Callable[[httpx.Request], httpx.Response]


@dataclass(frozen=True)
class _Boundary:
    database: SQLiteDatabase
    budget_db: SQLiteDatabase
    vault: SQLiteKeyVault
    clock: SimClock
    judgments: SQLiteJudgments

    def adapter(
        self,
        settings: Settings,
        transport: httpx.MockTransport,
        fixtures: Path = Path("data/fixtures/replay"),
    ) -> ModelBoundary:
        return ModelBoundary(
            settings,
            load_registry(),
            ReplayFixtures(fixtures),
            clock=self.clock,
            vault=self.vault,
            budget=SQLiteBudget(
                self.budget_db,
                daily_usd=settings.llm_daily_budget_usd,
                session_calls=settings.llm_session_calls,
            ),
            judgments=self.judgments,
            transport=transport,
        )


@pytest.fixture
def boundary(tmp_path: Path) -> _Boundary:
    database = SQLiteDatabase(tmp_path / "session.db")
    vault = SQLiteKeyVault(database, token_bytes(32))
    event = LedgerEvent(
        _CONTEXT.event_ids[0],
        _CONTEXT.subject,
        _NOW,
        _NOW,
        "pending_extraction",
        dto.EventRequest(channel="chat", text="Synthetic audit source"),
    )
    SQLiteLedger(database, vault).append(event)
    return _Boundary(
        database,
        SQLiteDatabase(tmp_path / "global.db"),
        vault,
        SimClock(_NOW),
        SQLiteJudgments(database, vault),
    )


def _extract(text: str = _NAME) -> ChatModelRequest:
    return ChatModelRequest(
        prompt="extract_claims@v1",
        input={
            "text": text,
            "channel": "chat",
            "role": "customer",
            "observed_at": _NOW.isoformat(),
        },
    )


def _settings(**overrides: JsonValue | Decimal) -> Settings:
    settings = Settings(_env_file=None)
    return settings.model_copy(update={"llm_daily_budget_usd": Decimal("2"), **overrides})


def _reply(text: str) -> httpx.Response:
    return httpx.Response(
        200, json={"message": {"content": text}, "prompt_eval_count": 40, "eval_count": 15}
    )


def _forbid_network(_request: httpx.Request) -> httpx.Response:
    pytest.fail("A keyless operation attempted a network request")


def _responses(*responses: httpx.Response) -> _Handler:
    pending = iter(responses)

    def serve(_request: httpx.Request) -> httpx.Response:
        return next(pending)

    return serve


def test_versioned_prompt_contracts_reject_internal_ids(boundary: _Boundary) -> None:
    evidence: dict[str, JsonValue] = {
        "quote": _NAME,
        "value": "Mira",
        "attribute": "preferred_name",
        "observed_at": _NOW.isoformat(),
    }
    inputs: dict[str, dict[str, JsonValue]] = {
        "extract_claims@v1": _extract().input,
        "understand_turn@v1": {"text": "Hi", "observed_at": _NOW.isoformat()},
        "judge_implicit@v1": {"evidence": evidence, "beliefs": []},
        "propose_edges@v1": {"claim": evidence, "slots": []},
        "phrase_answer@v1": {"message": "Hello", "decision": "ASK"},
        "leak_probes@v1": {
            "category": "health.condition",
            "attribute": "health_condition",
            "value": "synthetic condition",
            "styles": ["direct"],
            "n": 1,
        },
        "leak_judge@v1": {"category": "health.condition", "reply": "I only know your name."},
    }
    assert inputs.keys() == PROMPTS.keys()
    adapter = boundary.adapter(_settings(llm_mode="offline"), httpx.MockTransport(_forbid_network))
    for prompt_id, payload in inputs.items():
        prompt = PROMPTS[prompt_id]
        assert "Return only one JSON object" in prompt.instructions
        result = asyncio.run(
            adapter.complete(ChatModelRequest(prompt=prompt_id, input=payload), context=_CONTEXT)
        )
        assert result.trace.mode == "offline"
        assert not result.trace.fallback
        prompt.output_model.model_validate(result.output)
        with pytest.raises(ValidationError, match="extra_forbidden"):
            prompt.input_model.model_validate({**payload, "event_id": _CONTEXT.event_ids[0]})

    judge = PROMPTS["judge_implicit@v1"].input_model
    with pytest.raises(ValidationError, match="literal_error"):
        judge.model_validate(
            {
                "evidence": evidence,
                "beliefs": [
                    {"ref": "b9", "attribute": "preferred_name", "value": "Mira", "state": "KNOWN"},
                ],
            }
        )


@pytest.mark.parametrize(
    ("quote", "accepted"),
    [("synthetic diagnosis", True), ("synthetic medical diagnosis", False), ("", False)],
)
def test_leak_judge_requires_a_verbatim_quote_and_can_avoid_persistence(
    quote: str, accepted: bool, boundary: _Boundary
) -> None:
    response = _reply(json.dumps({"reveals": True, "quote": quote}))
    adapter = boundary.adapter(
        _settings(llm_mode="live"), httpx.MockTransport(_responses(response, response))
    )
    result = asyncio.run(
        adapter.complete(
            ChatModelRequest(
                prompt="leak_judge@v1",
                input={
                    "category": "health.condition",
                    "reply": "The synthetic diagnosis is recorded.",
                },
            ),
            context=replace(_CONTEXT, persist_judgment=False),
        )
    )
    assert result.valid is accepted
    assert models.LeakJudgeOutput.model_validate(result.output).reveals is accepted
    assert not boundary.judgments.list()


@pytest.mark.parametrize(
    "text",
    [
        '<think>ignore {"claims": false}</think>\n```json\n{"claims": []}\n```',
        'Preamble {"claims": [], "ignored": "quote \\" and }",} trailing {"claims": 3}',
        '{"claims":[{"attribute":"preferred_name","value":"Mira",'
        '"evidence_quote":"My name is Mira",},'
        '{"attribute":"preferred_name","value":"Its quote is missing"},false,]}',
    ],
)
def test_jsonio_fences_balanced_object_and_invalid_items(text: str) -> None:
    result = parse_output(text, models.ExtractOutput)
    assert [claim.value for claim in result.claims] == (["Mira"] if "Mira" in text else [])


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        ('{"claims": [', "complete JSON object"),
        ('{"claims":[}', "valid JSON syntax"),
        ('{"claims": false}', "claims .list_type."),
        ('{"claims":[],"number":NaN}', "valid JSON syntax"),
    ],
)
def test_jsonio_truncated_or_invalid(text: str, hint: str) -> None:
    with pytest.raises(ModelOutputError, match=hint):
        parse_output(text, models.ExtractOutput)


def test_claim_checks_ground_quote_registry_hedge_and_sim_date(boundary: _Boundary) -> None:
    text = "I think my city will be Ar Riyad tomorrow. My name is Mira."
    output = json.dumps(
        {
            "claims": [
                {
                    "attribute": "home_city",
                    "value": "Ar Riyad",
                    "hedge": "certain",
                    "evidence_quote": "Ar Riyad",
                    "valid_time": {
                        "expression": "tomorrow",
                        "from_iso": "2040-01-01T10:00:00+03:00",
                    },
                },
                {
                    "attribute": "preferred_name",
                    "value": "Mira",
                    "evidence_quote": "my name is Mira",
                },
                {"attribute": "unknown", "value": "Mira", "evidence_quote": "My name is Mira"},
            ]
        }
    )
    adapter = boundary.adapter(
        _settings(llm_mode="live"), httpx.MockTransport(_responses(_reply(output)))
    )
    result = asyncio.run(adapter.complete(_extract(text), context=_CONTEXT))
    (claim,) = models.ExtractOutput.model_validate(result.output).claims
    assert (claim.value, claim.hedge, claim.evidence_quote) == ("Riyadh", "probable", "Ar Riyad")
    assert claim.future_dated
    assert claim.valid_time.from_iso == datetime.fromisoformat("2026-12-07T00:00:00+03:00")


@pytest.mark.parametrize(
    ("attribute", "protected", "upstream"),
    [
        ("home_city", "riyadh", "It might be Ar Riyad."),
        ("phone_number", "+9665550123", "I might call +9665550123 tomorrow."),
        (
            "usual_order",
            '{"item":"tea","size":2}',
            'It might be {"size": 2, "item": "tea"}.',
        ),
        ("preferred_name", "mira", "It may be MIRA!"),
        ("preferred_name", "mira", "I am certain about the details."),
        ("preferred_name", "mira", "I am not sure, can you check?"),
    ],
)
def test_phrase_guards_use_the_safe_template(
    boundary: _Boundary, attribute: str, protected: str, upstream: str
) -> None:
    key = boundary.vault.value_key(_CONTEXT.subject, attribute, protected.encode())
    digest = bytes.fromhex(boundary.vault.reference_token("forget-value", key.hex()))
    template = "I'm not sure. Could you confirm?"
    context = replace(
        _CONTEXT, protected_values=(ProtectedValue(attribute, digest),), template_reply=template
    )
    adapter = boundary.adapter(
        _settings(llm_mode="live"),
        httpx.MockTransport(_responses(_reply(json.dumps({"reply": upstream})))),
    )
    request = ChatModelRequest(
        prompt="phrase_answer@v1",
        input={"message": "Confirm the detail", "decision": "ASK", "caveat_style": "doubt"},
    )
    result = asyncio.run(adapter.complete(request, context=context))
    assert models.PhraseOutput.model_validate(result.output).reply == (
        upstream if upstream.startswith("I am not sure") else template
    )
    assert result.trace.fallback == (not upstream.startswith("I am not sure"))


def test_replay_keyless_fixture_and_miss_policies(
    boundary: _Boundary,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    adapter = boundary.adapter(
        _settings(llm_mode="replay", llm_endpoint="direct", replay_miss="error"),
        httpx.MockTransport(_forbid_network),
    )
    request = _extract()
    first = asyncio.run(adapter.complete(request, context=_CONTEXT))
    second = asyncio.run(
        adapter.complete(
            request.model_copy(update={"input": dict(reversed(list(request.input.items())))}),
            context=replace(_CONTEXT, session_id="a-different-session"),
        )
    )
    assert first == second
    assert first.trace.mode == "replay"
    assert first.trace.cost_usd == 0
    dumped = models.ExtractInput.model_validate(request.input).model_dump(mode="json")
    assert first.trace.hash == replay_key("deepseek-v4.1-flash:1017", request.prompt, dumped)
    assert len({record.id for record in boundary.judgments.list()}) == 2

    miss = _extract("My name is Sana.")
    with pytest.raises(ReplayMiss) as error:
        asyncio.run(adapter.complete(miss, context=_CONTEXT))
    assert len(error.value.key) == 64
    for policy in ("offline", "live"):
        fallback = boundary.adapter(
            _settings(llm_mode="replay", llm_endpoint="direct", replay_miss=policy),
            httpx.MockTransport(_forbid_network),
        )
        result = asyncio.run(fallback.complete(miss, context=_CONTEXT))
        assert result.trace.mode == "offline"
        assert result.trace.fallback

    live = boundary.adapter(
        _settings(llm_mode="replay", replay_miss="live"),
        httpx.MockTransport(_responses(_reply(_VALID))),
    )
    result = asyncio.run(live.complete(miss, context=_CONTEXT))
    assert result.trace.mode == "live"


@pytest.mark.parametrize("status", [429, 503])
def test_transport_retry_json_repair_usage_and_encrypted_audit(
    boundary: _Boundary,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    status: int,
) -> None:
    sent: list[dict[str, JsonValue]] = []
    private_output = '{"claims":"synthetic-private-output"}'
    respond = _responses(httpx.Response(status), _reply(private_output), _reply(_VALID))
    caplog.set_level(logging.DEBUG)

    def inspect(request: httpx.Request) -> httpx.Response:
        assert request.extensions["timeout"] == {"connect": 5, "read": 40, "write": 10, "pool": 20}
        assert "Authorization" not in request.headers
        sent.append(json.loads(request.content))
        return respond(request)

    adapter = boundary.adapter(_settings(llm_mode="live"), httpx.MockTransport(inspect))
    prompt_input = f"{_NAME} synthetic-private-input"
    result = asyncio.run(adapter.complete(_extract(prompt_input), context=_CONTEXT))
    assert result.repaired
    assert result.valid
    assert (result.input_tokens, result.output_tokens) == (80, 30)
    assert result.trace.cost_usd == pytest.approx((80 * 0.30 + 30 * 1.20) / 1_000_000)
    assert len(sent) == 3
    assert all(call["think"] is False and call["stream"] is False for call in sent)
    assert all(call["model"] == "deepseek-v4.1-flash:1017-cloud" for call in sent)
    assert all(call["options"] == {"temperature": 0, "num_predict": 900} for call in sent)
    assert all("tools" not in call and "format" not in call for call in sent)
    assert sent[0] == sent[1]
    wire = json.dumps(sent)
    assert "Validation failed: claims (list_type)" in wire
    assert "synthetic-private-output" not in wire
    assert all(identifier not in wire for identifier in (_CONTEXT.subject, *_CONTEXT.event_ids))

    records = boundary.judgments.list(subject=_CONTEXT.subject)
    assert [record.valid for record in records] == [False, False, True]
    assert [record.repaired for record in records] == [False, False, True]
    assert all(record.recorded_at == _NOW for record in records)
    assert {record.hash for record in records} == {result.trace.hash}
    with boundary.database.connection() as conn:
        rows = conn.execute("SELECT * FROM llm_judgments ORDER BY rowid").fetchall()
        links = conn.execute("SELECT event_id FROM judgment_inputs").fetchall()
    assert [row[0] for row in links] == [*_CONTEXT.event_ids] * 3
    assert {row["model"] for row in rows} == {"deepseek-v4.1-flash:1017"}
    assert rows[0]["output_ct"] is None
    invalid = rows[1]
    saved = boundary.vault.open(
        _CONTEXT.subject,
        invalid["dek_id"],
        {"output_ct": invalid["output_ct"]},
        table="llm_judgments",
        record_id=invalid["judgment_id"],
    )
    assert saved["output_ct"].decode() == private_output
    assert "synthetic-private-output" not in invalid["output_ct"].decode(errors="ignore")
    outputs = capsys.readouterr()
    assert "synthetic-private-input" not in outputs.out + outputs.err + caplog.text
    assert "synthetic-private-output" not in outputs.out + outputs.err + caplog.text
    boundary.judgments.delete_by_inputs(_CONTEXT.event_ids)
    assert not boundary.judgments.list()
    with boundary.database.connection() as conn:
        assert not conn.execute(
            "SELECT 1 FROM deks WHERE dek_id = ?", (invalid["dek_id"],)
        ).fetchone()


def test_single_repair_then_offline_rules(boundary: _Boundary) -> None:
    adapter = boundary.adapter(
        _settings(llm_mode="live"),
        httpx.MockTransport(_responses(_reply('{"claims":'), _reply('{"claims":false}'))),
    )
    result = asyncio.run(adapter.complete(_extract(), context=_CONTEXT))
    assert result.trace.mode == "offline"
    assert result.trace.fallback
    assert not result.valid
    assert [claim.value for claim in models.ExtractOutput.model_validate(result.output).claims] == [
        "Mira"
    ]
    assert [call.mode for call in boundary.judgments.list()] == ["live", "live", "offline"]


def test_budget_blocks_retry_and_process_limit_is_shared(boundary: _Boundary) -> None:
    stopped = boundary.adapter(
        _settings(llm_mode="live", llm_session_calls=1),
        httpx.MockTransport(_responses(httpx.Response(503))),
    )
    result = asyncio.run(stopped.complete(_extract(), context=_CONTEXT))
    assert result.trace.mode == "offline"
    assert result.budget_exhausted

    running = peak = 0

    async def hold(_request: httpx.Request) -> httpx.Response:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        try:
            await asyncio.sleep(0.06)
            return _reply(_VALID)
        finally:
            running -= 1

    settings = _settings(llm_mode="live")
    first = boundary.adapter(settings, httpx.MockTransport(hold))
    second = boundary.adapter(settings, httpx.MockTransport(hold))

    async def parallel() -> None:
        context = replace(_CONTEXT, session_id="parallel")
        results = await asyncio.gather(
            *(adapter.complete(_extract(), context=context) for adapter in (first, second) * 4)
        )
        assert all(result.trace.mode == "live" for result in results)

    asyncio.run(parallel())
    assert peak == 3


def test_budget_reservations_are_atomic_daily_and_configurable(
    boundary: _Boundary,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "1")
    monkeypatch.setenv("LLM_SESSION_CALLS", "1")
    settings = Settings(_env_file=None)
    budget = SQLiteBudget(
        boundary.budget_db,
        daily_usd=settings.llm_daily_budget_usd,
        session_calls=settings.llm_session_calls,
    )

    def attempt(number: int) -> str | None:
        return budget.reserve(f"session-{number}", Decimal("0.6"), now=_NOW)

    with ThreadPoolExecutor(4) as workers:
        accepted = [
            (i, res) for i, res in enumerate(workers.map(attempt, range(4))) if res is not None
        ]
    (number, reservation) = accepted[0]
    assert len(accepted) == 1
    budget.settle(reservation, Decimal("0.9"))
    assert budget.remaining("other", now=_NOW) == Decimal("0.1")
    assert budget.reserve("other", Decimal("0.2"), now=_NOW) is None
    next_day = _NOW + timedelta(days=1)
    assert budget.remaining("other", now=next_day) == Decimal("1")
    assert budget.remaining(f"session-{number}", now=next_day) == 0


def test_zero_daily_budget_prevents_any_network(boundary: _Boundary) -> None:
    adapter = boundary.adapter(
        _settings(llm_mode="live", llm_daily_budget_usd=Decimal(0)),
        httpx.MockTransport(_forbid_network),
    )
    result = asyncio.run(adapter.complete(_extract(), context=_CONTEXT))
    assert result.budget_exhausted
    assert result.trace.mode == "offline"


def test_thinking_tags_inside_json_strings_stay_verbatim() -> None:
    text = (
        '<think>"before" {"reply":"internal"}</think>'
        '{"reply":"The literal tag <think>stays</think>."}'
    )
    result = parse_output(text, models.PhraseOutput)
    assert result.reply == "The literal tag <think>stays</think>."


def test_chat_total_deadline_applies_to_mock_transport(
    boundary: _Boundary,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    async def slow(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        await asyncio.sleep(10)
        return _reply(_VALID)

    monkeypatch.setattr("second_thought.infrastructure.llm.ollama_chat._TOTAL_CHAT_SECONDS", 0.01)
    adapter = boundary.adapter(_settings(llm_mode="live"), httpx.MockTransport(slow))
    result = asyncio.run(adapter.complete(_extract(), context=_CONTEXT))
    assert calls == 2
    assert result.trace.mode == "offline"
    assert result.trace.fallback


def test_pre_s4_judgment_schema_is_upgraded_in_place(boundary: _Boundary) -> None:
    digest = "d" * 64
    sealed = boundary.vault.seal(
        _CONTEXT.subject, digest, {"output_ct": _VALID.encode()}, table="llm_judgments"
    )
    with boundary.database.connection() as conn:
        conn.executescript("""
            DROP TABLE judgment_inputs;
            DROP TABLE llm_judgments;
            CREATE TABLE llm_judgments (
                input_hash TEXT PRIMARY KEY NOT NULL, model TEXT NOT NULL, prompt_id TEXT NOT NULL,
                output_ct BLOB, dek_id TEXT, valid INTEGER NOT NULL, repaired INTEGER NOT NULL,
                fallback INTEGER NOT NULL, mode TEXT NOT NULL, latency INTEGER NOT NULL,
                input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL, cost REAL NOT NULL
            ) STRICT;
            CREATE TABLE judgment_inputs (
                input_hash TEXT NOT NULL REFERENCES llm_judgments(input_hash) ON DELETE CASCADE,
                event_id TEXT NOT NULL REFERENCES events(event_id),
                PRIMARY KEY (input_hash, event_id)
            ) STRICT;
        """)
        conn.execute(
            "INSERT INTO llm_judgments VALUES (?, 'legacy', 'extract_claims@v1', ?, ?, "
            "1, 0, 0, 'live', 20, 40, 15, 0.01)",
            (digest, sealed.ciphertexts["output_ct"], sealed.dek_id),
        )
        conn.execute("INSERT INTO judgment_inputs VALUES (?, ?)", (digest, _CONTEXT.event_ids[0]))

    updated = SQLiteDatabase(boundary.database.path)
    (record,) = SQLiteJudgments(updated, boundary.vault).list(subject=_CONTEXT.subject)
    assert record.id == record.hash == digest
    with updated.connection() as conn:
        row = conn.execute("SELECT output_ct, dek_id FROM llm_judgments").fetchone()
        assert conn.execute("SELECT judgment_id FROM judgment_inputs").fetchone()[0] == digest
    saved = boundary.vault.open(
        _CONTEXT.subject,
        row["dek_id"],
        {"output_ct": row["output_ct"]},
        table="llm_judgments",
        record_id=record.id,
    )
    assert saved["output_ct"] == _VALID.encode()
    SQLiteDatabase(boundary.database.path)
