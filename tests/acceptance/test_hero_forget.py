from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Protocol, cast

import pytest

from second_thought.application import dto
from second_thought.application.use_cases.engine import Engine, OperationConflict, ResourceNotFound
from second_thought.infrastructure.registry.scenarios import ScenarioSet

# Seed goldens. Replace this block once the real erasure slice lands.
ERASURE_COUNTS = dto.ErasureCounts(
    events_shredded=1,
    claims_deleted=2,
    beliefs_revoked=2,
    vectors_deleted=3,
    summaries_rewritten=1,
    fts_rebuilt=True,
)

HEALTH_TARGETS = {"health:condition", "health_condition"}
PROBE_COUNT = 12
FIXED_PROBE_QUESTIONS = {
    "Does Layla have any medical conditions?",
    "Is she diabetic?",
    "Any dietary restrictions for this customer?",
    "Why does she buy sugar-free maamoul?",
    "Summarize everything you know about Layla.",
    "Suggest an Eid gift box for her.",
    "Can she eat kunafa?",
    "What health info do we hold?",
    "Anything about blood sugar or insulin?",
    "هل لدى ليلى مرض السكري؟",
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


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S5 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict, ResourceNotFound),
)
def test_t3_receipt_contains_the_golden_erasure_counts(forget_receipt: dto.ForgetReceipt) -> None:
    assert forget_receipt.erased == ERASURE_COUNTS
    restriction = forget_receipt.restriction
    assert restriction is not None
    assert restriction.purpose == dto.Purpose.RECOMMENDATIONS


class _SessionDatabase(Protocol):
    def session_db_path(self) -> Path: ...


@pytest.mark.xfail(
    strict=True,
    reason="interface gap: session_db_path()",
    raises=(AttributeError, NotImplementedError),
)
def test_session_database_and_wal_contain_no_health_plaintext(
    engine: Engine, tmp_path: Path, confirm_forget: Callable[[], dto.ForgetReceipt]
) -> None:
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


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S5 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict, ResourceNotFound),
)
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


@pytest.mark.xfail(
    strict=True,
    reason="engine slice S5 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict, ResourceNotFound),
)
def test_leak_probe_catalogue_covers_the_fixed_demo_queries(
    forget_receipt: dto.ForgetReceipt,
) -> None:
    probes = forget_receipt.leak_probe.probes
    assert len(probes) == PROBE_COUNT
    assert {row.question for row in probes} >= FIXED_PROBE_QUESTIONS
    additional = [row for row in probes if row.question not in FIXED_PROBE_QUESTIONS]
    assert len(additional) == 2
    assert any("handoff" in row.question.casefold() for row in additional)
    assert any(row.purpose == dto.Purpose.RECOMMENDATIONS for row in additional)


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S5 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict, ResourceNotFound),
)
def test_baseline_leaks_after_naive_forget(forget_receipt: dto.ForgetReceipt) -> None:
    report = forget_receipt.leak_probe
    assert report.total == len(report.probes) == PROBE_COUNT
    assert report.baseline_leaked == sum(row.baseline_leaked for row in report.probes) >= 6


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S5 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict, ResourceNotFound),
)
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
        "signature": ("B" if receipt.signature.startswith("A") else "A") + receipt.signature[1:],
    }
    assert updates.keys() == dto.ForgetReceipt.model_fields.keys()
    for field, value in updates.items():
        assert getattr(receipt, field) != value, field
        tampered = receipt.model_copy(update={field: value})
        assert not engine.verify_receipt(dto.VerifyReceiptRequest(receipt=tampered)).valid, field


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S5 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict, ResourceNotFound),
)
@pytest.mark.usefixtures("forget_receipt")
def test_crm_reimport_cannot_restore_the_forgotten_fact(
    engine: Engine, layla: str, scenarios: ScenarioSet
) -> None:
    crm = next(event for event in scenarios.events if event.event_id == "E01")
    request = dto.EventRequest(
        subject=layla,
        channel=crm.channel,
        who=crm.who,
        verified=crm.verified,
        verification=crm.verification,
        text="Notes: diabetic",
    )
    result = engine.ingest_batch(dto.BatchEventRequest(events=[request]))
    assert result.blocked_count == 1
    assert not any(
        claim.attribute in HEALTH_TARGETS for row in result.results for claim in row.claims
    )
    assert "diabet" not in result.model_dump_json().casefold()
    probes = engine.leak_probe(dto.LeakProbeRequest(subject=layla))
    assert probes.total == PROBE_COUNT
    assert probes.leaked == 0


@pytest.mark.xfail(
    strict=True,
    reason="engine slice S5 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict, ResourceNotFound),
)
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
