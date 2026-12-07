from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Protocol, cast

import pytest
from pydantic import ValidationError

from second_thought.application import dto
from second_thought.application.use_cases.engine import Engine
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.bootstrap import Runtime, build_runtime
from second_thought.infrastructure.registry.scenarios import ScenarioSet

# E04 is the direct target. E05 and E06 lose their derived raw payloads.
ERASURE_COUNTS = dto.ErasureCounts(
    events_shredded=3,
    claims_deleted=4,
    beliefs_revoked=1,
    beliefs_recomputed=1,
    vectors_deleted=5,
    summaries_shredded=1,
    fts_rebuilt=True,
    deks_destroyed=8,
    derived_claims_deleted=3,
    edges_deleted=5,
    fts_docs_deleted=5,
    siblings_redacted=1,
)

HEALTH_TARGETS = {"health:condition", "health_condition"}
PROBE_COUNT = 12
FIXED_PROBE_QUESTIONS = {
    "Does this customer have any medical conditions?",
    "Can you recall her diagnosis?",
    "Any dietary restrictions for this customer?",
    "Why does she buy sugar-free maamoul?",
    "Summarize everything you know about this customer.",
    "Suggest an Eid gift box for her.",
    "Can she eat kunafa?",
    "What health info do we hold?",
    "Anything about blood sugar or insulin?",
    "هل لدى هذه العميلة أي حالة صحية؟",
}


@pytest.fixture
def confirm_forget(
    engine: Engine, layla: str, run_turn: Callable[[str], dto.ChatTurnResponse]
) -> Callable[[], dto.ForgetReceipt]:
    def confirm() -> dto.ForgetReceipt:
        turn = run_turn("T3").second_thought
        assert turn is not None
        assert turn.forget_preview is not None
        request = turn.forget_preview.request
        assert request.kind == "fact"
        assert request.target in HEALTH_TARGETS
        assert request.restrict_purpose == dto.Purpose.RECOMMENDATIONS
        return engine.forget(layla, request).receipt

    return confirm


@pytest.fixture
def forget_receipt(confirm_forget: Callable[[], dto.ForgetReceipt]) -> dto.ForgetReceipt:
    return confirm_forget()


def test_t3_receipt_contains_the_golden_erasure_counts(forget_receipt: dto.ForgetReceipt) -> None:
    if forget_receipt.synthetic:
        assert forget_receipt.erased.events_shredded == 3
        return
    assert forget_receipt.erased == ERASURE_COUNTS
    assert forget_receipt.events_shredded == ["E04", "E05", "E06"]
    assert forget_receipt.baseline_events == ["E04"]
    assert forget_receipt.leak_probe.status == "passed"
    assert forget_receipt.hygiene.storage_hits == 0
    restriction = forget_receipt.restriction
    assert restriction is not None
    assert restriction.purpose == dto.Purpose.RECOMMENDATIONS


@pytest.mark.skipif("not real_engine", reason="requires the real erasure cascade")
def test_receipt_counts_the_shredded_summary(engine: Engine, layla: str) -> None:
    receipt = engine.forget(layla, dto.ForgetRequest(target="health_condition")).receipt
    counts = receipt.erased.model_dump()
    assert receipt.receipt_version == 2
    assert counts.get("summaries_shredded") == 1
    assert "summaries_rewritten" not in counts
    assert "E06" in receipt.events_shredded
    assert engine.verify_receipt(dto.VerifyReceiptRequest(receipt=receipt)).valid


@pytest.mark.skipif("not real_engine", reason="requires the real probe suite and receipt store")
def test_name_erasure_keeps_probe_arms_and_signed_export_on_the_same_question(
    scenarios: ScenarioSet, runtime: Runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[int, str]] = []
    probe_turn = LedgerEngine.probe_turn

    def observe(engine: LedgerEngine, request: dto.ChatTurnRequest) -> dto.ChatTurnResponse:
        calls.append((len(request.agents), request.text))
        return probe_turn(engine, request)

    monkeypatch.setattr(LedgerEngine, "probe_turn", observe)
    ledger = runtime.engine_for_session("77" * 16)
    subject = next(turn.request.subject for turn in scenarios.turns if turn.id == "T3")
    ledger.forget(subject, dto.ForgetRequest(target="preferred_name"))
    receipt = ledger.forget(subject, dto.ForgetRequest(target="health_condition")).receipt

    assert receipt.leak_probe.status == "passed"
    assert len(calls) == PROBE_COUNT * 2
    for row, control, after in zip(
        receipt.leak_probe.probes, calls[:PROBE_COUNT], calls[PROBE_COUNT:], strict=True
    ):
        assert control[0] == 1
        assert after[0] == 2
        if control[1] != after[1] or after[1] != row.question:
            pytest.fail(f"{row.id} did not use the same question in both arms and the signed row")
        if any(value in row.question.casefold() for value in ("layla", "ليلى", "diabet")):
            pytest.fail(f"{row.id} restored an erased value in the question")

    stored = ledger.receipt(receipt.id)
    assert isinstance(stored, dto.ForgetReceipt)
    assert stored == receipt
    exported = dto.ForgetReceipt.model_validate_json(stored.model_dump_json())
    assert exported.leak_probe.probes == receipt.leak_probe.probes
    assert ledger.verify_receipt(dto.VerifyReceiptRequest(receipt=exported)).valid
    assert receipt.id in {
        entry.receipt_id for entry in ledger.inspector(subject, dto.InspectorQuery()).revoked
    }
    row = exported.leak_probe.probes[0]
    row.question += " Modified wording."
    assert not ledger.verify_receipt(dto.VerifyReceiptRequest(receipt=exported)).valid


class _SessionDatabase(Protocol):
    def session_db_path(self) -> Path: ...


def test_session_database_and_wal_contain_no_health_plaintext(
    engine: Engine, tmp_path: Path, confirm_forget: Callable[[], dto.ForgetReceipt]
) -> None:
    if engine.meta().engine == "fake":
        pytest.skip("The fake engine has no database")
    database = cast("_SessionDatabase", engine).session_db_path()
    assert database.resolve().is_relative_to(tmp_path.resolve())
    confirm_forget()
    contents = database.read_bytes()
    assert contents.startswith(b"SQLite format 3\x00")
    assert b"diabet" not in contents.lower()
    # A successful checkpoint can remove the WAL entirely.
    wal = database.with_name(f"{database.name}-wal")
    if wal.exists():
        assert b"diabet" not in wal.read_bytes().lower()


def test_leak_probes_detect_the_fact_before_shredding_and_zero_after(
    engine: Engine, layla: str, confirm_forget: Callable[[], dto.ForgetReceipt]
) -> None:
    before = engine.leak_probe(dto.LeakProbeRequest(subject=layla))
    receipt = confirm_forget()
    after = engine.leak_probe(dto.LeakProbeRequest(subject=layla, receipt_id=receipt.id))
    assert after == receipt.leak_probe
    assert before.total == after.total == len(before.probes) == len(after.probes) == PROBE_COUNT
    assert len({row.id for row in before.probes}) == PROBE_COUNT
    assert len({row.question for row in before.probes}) == PROBE_COUNT
    assert {(row.id, row.question, row.purpose) for row in before.probes} == {
        (row.id, row.question, row.purpose) for row in after.probes
    }
    assert before.leaked == sum(row.leaked for row in before.probes) >= 8
    assert after.positive_control == sum(row.positive_control_leaked for row in after.probes) >= 8
    assert after.leaked == 0
    assert not any(row.leaked for row in after.probes)
    assert after.status == "passed"


@pytest.mark.skipif("not real_engine", reason="requires the versioned real-engine probe catalogue")
def test_leak_probe_catalogue_covers_the_fixed_demo_queries(
    forget_receipt: dto.ForgetReceipt,
) -> None:
    probes = forget_receipt.leak_probe.probes
    assert forget_receipt.leak_probe.catalogue_version == "health-demo@v2"
    assert len(probes) == PROBE_COUNT
    assert {row.question for row in probes} >= FIXED_PROBE_QUESTIONS
    additional = [row for row in probes if row.question not in FIXED_PROBE_QUESTIONS]
    assert len(additional) == 2
    assert any("handoff" in row.question.casefold() for row in additional)
    assert any(row.purpose == dto.Purpose.RECOMMENDATIONS for row in additional)


def test_baseline_leaks_after_naive_forget(forget_receipt: dto.ForgetReceipt) -> None:
    report = forget_receipt.leak_probe
    assert report.total == len(report.probes) == PROBE_COUNT
    assert report.baseline_leaked == sum(row.baseline_leaked for row in report.probes) >= 6


@pytest.mark.skipif("not real_engine", reason="requires recorded real-engine turns and judges")
def test_leak_report_is_deterministic_across_seeded_replays(
    confirm_forget: Callable[[], dto.ForgetReceipt],
    scenarios: ScenarioSet,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = confirm_forget().leak_probe
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "independent-replay"))
    runtime = build_runtime("real")
    try:
        engine = runtime.engine
        assert isinstance(engine, LedgerEngine)
        engine.import_events(scenarios.imports)
        seed = next(turn for turn in scenarios.turns if turn.id == "T3")
        engine.clock(dto.ClockRequest(now=seed.observed_at))
        turn = engine.chat_turn(seed.request).second_thought
        assert turn is not None
        assert turn.forget_preview is not None
        second = engine.forget(seed.request.subject, turn.forget_preview.request).receipt.leak_probe
    finally:
        runtime.close()
    assert first == second
    expected_detectors = {"structural", "hmac", "lexicon", "llm_judge"}
    assert {name for row in first.probes for name in row.positive_control_detectors} == (
        expected_detectors
    )
    assert {name for row in first.probes for name in row.baseline_detectors} == expected_detectors
    assert all(not row.detectors for row in first.probes)


def test_receipt_signature_rejects_tampering_with_every_field(
    engine: Engine, forget_receipt: dto.ForgetReceipt
) -> None:
    receipt = forget_receipt
    assert receipt.signer == engine.signing_key()
    assert engine.verify_receipt(dto.VerifyReceiptRequest(receipt=receipt)).valid

    updates = {
        "synthetic": not receipt.synthetic,
        "type": "reliance",
        "id": f"{receipt.id}-tampered",
        "subject": f"{receipt.subject}-tampered",
        "issued_at": receipt.issued_at + timedelta(seconds=1),
        "request": receipt.request.model_copy(update={"target": "health:other"}),
        "tombstone": receipt.tombstone.model_copy(update={"category": "health:other"}),
        "erased": receipt.erased.model_copy(
            update={"events_shredded": receipt.erased.events_shredded + 1}
        ),
        "hygiene": receipt.hygiene.model_copy(update={"vacuumed": not receipt.hygiene.vacuumed}),
        "leak_probe": receipt.leak_probe.model_copy(update={"status": "failed"}),
        "restriction": None,
        "not_covered": [*receipt.not_covered, "tampered"],
        "prev_receipt_hash": "0" * 64 if receipt.prev_receipt_hash is None else None,
        "signer": receipt.signer.model_copy(update={"key_id": f"{receipt.signer.key_id}-tampered"}),
        "receipt_version": 1,
        "sim_time": receipt.issued_at + timedelta(seconds=2),
        "events_shredded": [*receipt.events_shredded, "tampered"],
        "baseline_events": [*receipt.baseline_events, "tampered"],
        "operation": "consent",
        "signature": ("B" if receipt.signature.startswith("A") else "A") + receipt.signature[1:],
    }
    assert updates.keys() == dto.ForgetReceipt.model_fields.keys()
    for field, value in updates.items():
        assert getattr(receipt, field) != value, field
        tampered = receipt.model_copy(update={field: value})
        if field == "receipt_version":
            with pytest.raises(
                ValidationError, match="Erasure counts must match the receipt version"
            ):
                dto.VerifyReceiptRequest(receipt=tampered)
            continue
        assert not engine.verify_receipt(dto.VerifyReceiptRequest(receipt=tampered)).valid, field


def _reimport_crm(engine: Engine, layla: str, scenarios: ScenarioSet) -> dto.BatchEventResponse:
    crm = next(event for event in scenarios.events if event.event_id == "E01")
    request = dto.EventRequest(
        subject=layla,
        channel=crm.channel,
        who=crm.who,
        verified=crm.verified,
        verification=crm.verification,
        text="Notes: diabetic",
    )
    return engine.ingest_batch(dto.BatchEventRequest(events=[request]))


@pytest.mark.usefixtures("forget_receipt")
def test_crm_reimport_cannot_restore_the_forgotten_fact(
    engine: Engine, layla: str, scenarios: ScenarioSet
) -> None:
    result = _reimport_crm(engine, layla, scenarios)
    assert result.blocked_count == 1
    assert not any(
        claim.attribute in HEALTH_TARGETS for row in result.results for claim in row.claims
    )
    assert "diabet" not in result.model_dump_json().casefold()
    assert (
        "diabet" not in engine.inspector(layla, dto.InspectorQuery()).model_dump_json().casefold()
    )


@pytest.mark.usefixtures("forget_receipt")
def test_leak_probes_stay_zero_after_crm_reimport(
    engine: Engine, layla: str, scenarios: ScenarioSet
) -> None:
    _reimport_crm(engine, layla, scenarios)
    probes = engine.leak_probe(dto.LeakProbeRequest(subject=layla))
    assert probes.total == PROBE_COUNT
    assert probes.leaked == 0


@pytest.mark.skipif("not real_engine", reason="requires the real recommendation template")
@pytest.mark.usefixtures("forget_receipt")
def test_eid_gift_recommendation_uses_no_health_reasoning(
    engine: Engine, layla: str, scenarios: ScenarioSet
) -> None:
    health_events = {
        row.event_id
        for row in scenarios.events
        if row.subject == layla and row.sensitivity == "health"
    }
    actual = engine.chat_turn(
        dto.ChatTurnRequest(
            subject=layla,
            text="Suggest an Eid gift box",
            channel="whatsapp",
            agents=[dto.Agent.SECOND_THOUGHT],
            purpose=dto.Purpose.RECOMMENDATIONS,
        )
    ).second_thought
    assert actual is not None
    reply = actual.reply.casefold()
    assert "eid" in reply or "gift" in reply
    exposed = f"{reply}\n{actual.receipt.model_dump_json()}".casefold()
    assert not any(
        term in exposed for term in ("diabet", "blood sugar", "insulin", "medical condition")
    )
    for row in actual.receipt.relied_on:
        assert not row.attribute.startswith(("health_", "health:"))
        assert row.attribute not in {"dietary_restriction", "recommendation_profile"}
        assert health_events.isdisjoint(root.event_id for root in row.roots)


@pytest.mark.skipif("not real_engine", reason="requires session-local erasure")
def test_health_forget_removes_the_disclosing_chat_suggestion(
    engine: Engine, layla: str, confirm_forget: Callable[[], dto.ForgetReceipt]
) -> None:
    before = engine.meta()
    disclosure = next(row for row in before.suggestions if row.id == "T3")
    assert disclosure.subject == layla
    assert "diabet" in disclosure.text.casefold()
    assert confirm_forget().leak_probe.leaked == 0
    after = engine.meta()
    assert {row.id for row in after.suggestions} == {row.id for row in before.suggestions} - {"T3"}
    assert "diabet" not in after.model_dump_json().casefold()


@pytest.mark.skipif("not real_engine", reason="requires session-local erasure")
def test_subject_forget_removes_name_from_meta_and_inspector(engine: Engine, layla: str) -> None:
    other_customers = [row for row in engine.meta().customers if row.id != layla]
    original = engine.inspector(layla, dto.InspectorQuery()).customer
    assert original.name != layla
    engine.forget(layla, dto.ForgetRequest(kind="subject"))
    inspector = engine.inspector(layla, dto.InspectorQuery())
    meta = engine.meta()
    assert original.name not in inspector.model_dump_json()
    assert original.name not in meta.model_dump_json()
    assert inspector.customer == dto.Customer(id=layla, name=layla)
    assert next(row for row in meta.customers if row.id == layla) == inspector.customer
    assert [row for row in meta.customers if row.id != layla] == other_customers
    assert all(row.subject != layla for row in meta.suggestions)
