"""S5 acceptance against the public real engine and its on-disk database."""

import json
import os
import sqlite3
from asyncio import run
from base64 import b64decode, b64encode
from collections.abc import AsyncIterator, Iterator
from contextlib import closing
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from secrets import token_bytes
from typing import cast

import httpx
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from second_thought.application import dto
from second_thought.application.ports.storage import JudgmentRecord, SearchRequest
from second_thought.application.use_cases.engine import Engine, ResourceNotFound
from second_thought.application.use_cases.forget import canonical_receipt
from second_thought.application.use_cases.ingest_event import EventImport
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.bootstrap import Runtime, build_runtime
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.crypto.signing import verify_signature
from second_thought.infrastructure.registry.scenarios import ScenarioSet
from second_thought.infrastructure.sqlite.database import SQLiteDatabase
from second_thought.infrastructure.sqlite.judgments import SQLiteJudgments
from second_thought.interfaces.cli.main import main
from second_thought.interfaces.http.app import create_app

pytestmark = pytest.mark.skipif("not real_engine", reason="requires the real SQLite engine")

type WebSession = tuple[httpx.AsyncClient, LedgerEngine]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def web(runtime: Runtime) -> AsyncIterator[WebSession]:
    transport = httpx.ASGITransport(app=create_app(runtime=runtime))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/meta")
        assert response.status_code == 200
        sid = client.cookies["st_sid"].split(".")[0]
        engine = runtime.engine_for_session(sid)
        assert isinstance(engine, LedgerEngine)
        yield client, engine


def _contents(database: Path) -> tuple[bytes, bytes]:
    wal = database.with_name(f"{database.name}-wal")
    return database.read_bytes(), wal.read_bytes() if wal.exists() else b""


@pytest.mark.anyio
async def test_http_preview_is_byte_read_only_and_receipt_verifies(
    layla: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    web: WebSession,
) -> None:
    client, ledger = web
    before = _contents(ledger.session_db_path())
    endpoint = f"/api/subjects/{layla}/forget"
    response = await client.post(f"{endpoint}/preview", json={"target": "health_condition"})
    assert response.status_code == 200
    preview = dto.ForgetPreview.model_validate(response.json())
    assert preview.affected_events == ["E04", "E05", "E06"]
    assert _contents(ledger.session_db_path()) == before

    executed = await client.post(endpoint, json={"target": "health_condition"})
    assert executed.status_code == 200
    receipt = dto.ForgetResponse.model_validate(executed.json()).receipt
    assert receipt.erased == preview.counts.model_copy(update={"fts_rebuilt": True})
    assert receipt.leak_probe.status == "passed"
    assert receipt.leak_probe.total == 12
    assert receipt.leak_probe.leaked == 0
    assert receipt.leak_probe.positive_control == 9
    assert receipt.id
    assert (await client.get(f"/api/receipts/{receipt.id}")).json() == executed.json()["receipt"]
    assert (
        await client.get("/.well-known/second-thought-signing-key")
    ).json() == receipt.signer.model_dump()
    probe_request = {"subject": layla, "receipt_id": receipt.id}
    for response in (
        await client.get("/api/leak-probe", params=probe_request),
        await client.post("/api/leak-probe", json=probe_request),
    ):
        assert response.status_code == 200
        assert response.json() == executed.json()["receipt"]["leak_probe"]
    wrong_subject = {**probe_request, "subject": "C-1002"}
    assert (await client.get("/api/leak-probe", params=wrong_subject)).status_code == 404
    verification = await client.post(
        "/api/receipts/verify", json={"receipt": executed.json()["receipt"]}
    )
    assert verification.json() == {"id": receipt.id, "valid": True}

    local_file = tmp_path / "receipt.json"
    local_file.write_text(receipt.model_dump_json())
    assert main(["verify-receipt", str(local_file)]) == 0
    assert capsys.readouterr().out.strip() == "VALID"
    local_file.write_text(receipt.model_copy(update={"events_shredded": []}).model_dump_json())
    assert main(["verify-receipt", str(local_file)]) == 1
    assert capsys.readouterr().out.strip() == "INVALID"


def test_subject_forget_erases_future_claims_and_revisions_after_rewind(
    engine: Engine,
    layla: str,
    scenarios: ScenarioSet,
) -> None:
    db = cast("LedgerEngine", engine).session_db_path()
    with closing(sqlite3.connect(db)) as conn:
        old_claim_ids = {
            row[0]
            for row in conn.execute(
                "SELECT claim_id FROM claims WHERE subject_id = ?",
                (layla,),
            )
        }
        old_beliefs = {
            row[0]
            for row in conn.execute(
                "SELECT belief_id FROM beliefs WHERE subject_id = ?",
                (layla,),
            )
        }
    assert old_claim_ids
    assert old_beliefs
    engine.clock(dto.ClockRequest(now=scenarios.demo_now - timedelta(days=365)))
    request = dto.ForgetRequest(kind="subject")
    preview = engine.forget_preview(layla, request)
    assert preview.counts.claims_deleted == len(old_claim_ids)
    actual = engine.forget(layla, request).receipt
    assert actual.events_shredded == preview.affected_events
    assert actual.leak_probe.total == 12
    assert actual.leak_probe.positive_control == actual.leak_probe.leaked == 0
    assert actual.leak_probe.status == "inconclusive"
    assert engine.verify_receipt(dto.VerifyReceiptRequest(receipt=actual)).valid
    engine.clock(dto.ClockRequest(now=scenarios.demo_now))
    inspector = engine.inspector(layla, dto.InspectorQuery())
    assert not inspector.groups
    assert {row.id for row in inspector.events if row.status == "shredded"} == set(
        actual.events_shredded
    )
    graph = engine.graph(layla, dto.GraphQuery())
    assert not any(node.data.type in {"claim", "belief"} for node in graph.nodes)
    assert {row.id for row in graph.timeline if row.status == "shredded"} == set(
        actual.events_shredded
    )
    for attribute in preview.affected_attributes:
        historic = engine.as_of(layla, dto.AsOfQuery(attribute=attribute))
        assert historic.belief is historic.current is None
    with closing(sqlite3.connect(db)) as conn:
        assert not conn.execute("SELECT 1 FROM claims WHERE subject_id = ?", (layla,)).fetchone()
        assert not conn.execute("SELECT 1 FROM beliefs WHERE subject_id = ?", (layla,)).fetchone()
        assert not old_beliefs.intersection(
            row[0] for row in conn.execute("SELECT belief_id FROM belief_events")
        )


@pytest.mark.parametrize(("erase", "survives"), [("O02", "O03"), ("O03", "O02")])
def test_omar_keeps_exactly_the_other_independent_tier_root(
    engine: Engine,
    scenarios: ScenarioSet,
    erase: str,
    survives: str,
) -> None:
    omar = next(row.subject for row in scenarios.events if row.event_id == erase)
    assert omar is not None
    receipt = engine.forget(omar, dto.ForgetRequest(kind="event", target=erase)).receipt
    assert receipt.erased.beliefs_recomputed >= 1
    (belief,) = engine.belief(omar, "loyalty_tier").candidates
    assert belief.value == "gold"
    assert belief.independent_roots == belief.mentions == len(belief.roots) == 1
    assert belief.roots[0].event_id == survives


def _import_fixture(engine: Engine, request: dto.EventRequest) -> None:
    cast("LedgerEngine", engine).import_events([EventImport(request, engine.meta().now)])


@pytest.mark.parametrize(
    ("diagnosis", "restatement"),
    [("diabetes", "diabetes"), ("zqcondition", "metformin"), ("zqcondition", "zqcondition")],
    ids=["mixed-record", "lexicon-only", "hmac-only"],
)
def test_forgetting_diagnosis_shreds_restating_sibling_but_preserves_language(
    runtime: Runtime, diagnosis: str, restatement: str
) -> None:
    engine = cast("LedgerEngine", runtime.engine)
    subject = "C-mixed-forget"
    diet = f"Low sugar because I have {restatement}"
    _import_fixture(
        engine,
        dto.EventRequest(
            subject=subject,
            event_id="mixed-disclosure",
            channel="whatsapp",
            verified=True,
            purposes=[dto.Purpose.SUPPORT],
            fields={
                "health_condition": diagnosis,
                "dietary_restriction": diet,
                "preferred_language": "en",
            },
        ),
    )
    search = SearchRequest(subject, dto.Purpose.SUPPORT, restatement)
    before = engine.graph(subject, dto.GraphQuery())
    (diet_claim,) = (
        node.data.claim
        for node in before.nodes
        if node.data.claim and node.data.claim.attribute == "dietary_restriction"
    )
    assert diet_claim.id in {hit.id for hit in run(engine.search(search)).hits}

    request = dto.ForgetRequest(target="health_condition")
    preview = engine.forget_preview(subject, request)
    receipt = engine.forget(subject, request).receipt
    inspector = engine.inspector(subject, dto.InspectorQuery())
    graph = engine.graph(subject, dto.GraphQuery())
    assert restatement not in inspector.model_dump_json().casefold()
    assert restatement not in graph.model_dump_json().casefold()
    assert any(
        node.data.belief
        and node.data.belief.attribute == "preferred_language"
        and node.data.belief.value == "en"
        for node in graph.nodes
    )
    assert diet_claim.id not in {hit.id for hit in run(engine.search(search)).hits}
    assert receipt.hygiene.storage_hits == 0
    assert receipt.erased == preview.counts.model_copy(update={"fts_rebuilt": True})
    assert receipt.erased.events_shredded == 1
    assert receipt.erased.claims_deleted == 2
    assert receipt.erased.derived_claims_deleted == 0
    assert receipt.erased.siblings_redacted == 1
    assert receipt.erased.model_dump().get("siblings_shredded") == 1
    assert engine.verify_receipt(dto.VerifyReceiptRequest(receipt=receipt)).valid


@pytest.mark.anyio
async def test_probe_endpoints_leave_both_databases_byte_read_only(
    layla: str, web: WebSession
) -> None:
    client, ledger = web
    path = ledger.session_db_path()
    baseline = path.with_suffix(".baseline.db")
    before = _contents(path), _contents(baseline)
    body = {"subject": layla}
    post = await client.post("/api/leak-probe", json=body)
    get = await client.get("/api/leak-probe", params=body)
    assert get.status_code == post.status_code == 200
    assert get.json() == post.json()
    report = dto.LeakProbeResponse.model_validate(get.json())
    assert report.leaked >= 8
    assert (_contents(path), _contents(baseline)) == before


def test_clock_erases_expired_attribute_and_purpose_but_preserves_new_captures(
    engine: Engine, layla: str
) -> None:
    start = engine.meta().now
    attribute = "authorized_pickup"
    for id, purpose, fields in (
        ("retention-attribute", dto.Purpose.FULFILMENT, {attribute: "zqexpiredpickup"}),
        ("retention-purpose", dto.Purpose.ANALYTICS, {}),
    ):
        _import_fixture(
            engine,
            dto.EventRequest(
                subject=layla,
                event_id=id,
                channel="whatsapp",
                text=f"Synthetic capture {id}",
                purposes=[purpose],
                fields=fields,
            ),
        )
    engine.clock(dto.ClockRequest(now=start + timedelta(days=29)))
    assert {row.value for row in engine.belief(layla, attribute).candidates} == {"zqexpiredpickup"}
    _import_fixture(
        engine,
        dto.EventRequest(
            subject=layla,
            event_id="retention-fresh",
            channel="whatsapp",
            purposes=[dto.Purpose.FULFILMENT],
            fields={attribute: "zqfreshpickup"},
        ),
    )
    engine.clock(dto.ClockRequest(advance_seconds=2 * 86400))
    assert {row.value for row in engine.belief(layla, attribute).candidates} == {"zqfreshpickup"}
    inspector = engine.inspector(layla, dto.InspectorQuery())
    receipts = [engine.receipt(row.receipt_id) for row in inspector.revoked]
    assert len(receipts) == 2
    assert {
        (receipt.request.kind, receipt.request.target, tuple(receipt.events_shredded))
        for receipt in receipts
        if isinstance(receipt, dto.ForgetReceipt)
    } == {
        ("retention", attribute, ("retention-attribute",)),
        ("retention", "purpose:analytics", ("retention-purpose",)),
    }
    for receipt in receipts:
        assert isinstance(receipt, dto.ForgetReceipt)
        assert engine.verify_receipt(dto.VerifyReceiptRequest(receipt=receipt)).valid
        assert receipt.hygiene.vacuumed
        assert receipt.hygiene.storage_hits == (0 if receipt.request.target == attribute else None)
    assert all(
        b"zqexpiredpickup" not in file
        for file in _contents(cast("LedgerEngine", engine).session_db_path())
    )
    engine.clock(dto.ClockRequest(advance_seconds=1))
    assert engine.inspector(layla, dto.InspectorQuery()).revoked == inspector.revoked


def test_filtered_inspector_checks_capture_for_text_and_derived_events(engine: Engine) -> None:
    subject = "s5-purpose-inspector"
    for id, purposes, parents, source_ref in (
        ("captured-other", [dto.Purpose.SUPPORT], [], None),
        ("unrelated-public", [dto.Purpose.MARKETING], [], None),
        ("derived-other", [dto.Purpose.SUPPORT], ["captured-other"], None),
        ("derived-broader", [dto.Purpose.MARKETING], [], "captured-other"),
    ):
        _import_fixture(
            engine,
            dto.EventRequest(
                event_id=id,
                subject=subject,
                channel="summary" if parents or source_ref else "whatsapp",
                text="Synthetic message without structured facts",
                purposes=purposes,
                derived_from=parents,
                source_ref=source_ref,
            ),
        )
    filtered = engine.inspector(subject, dto.InspectorQuery(purpose=dto.Purpose.MARKETING))
    assert [row.id for row in filtered.events] == ["unrelated-public"]
    assert len(engine.inspector(subject, dto.InspectorQuery()).events) == 4


@pytest.mark.parametrize(
    ("channel", "who"),
    [
        ("crm_import", "system:crm"),
        ("operator_note", "third_party:synthetic"),
        ("summary", "agent:synthetic"),
        ("agent_inference", "agent:synthetic"),
    ],
)
@pytest.mark.parametrize("phrase", ["T2D", "blood sugar", "metformin"])
def test_tombstones_block_paraphrases_from_other_sources(
    engine: Engine,
    layla: str,
    channel: str,
    who: str,
    phrase: str,
) -> None:
    engine.forget(layla, dto.ForgetRequest(kind="category", target="health"))
    response = engine.ingest(
        dto.EventRequest(
            subject=layla,
            channel=channel,
            who=who,
            text=f"Notes: {phrase}",
        )
    )
    assert response.blocked_count == 1
    assert not response.claims
    assert not response.pending_consents
    assert phrase.casefold() not in response.model_dump_json().casefold()
    db = cast("LedgerEngine", engine).session_db_path()
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute(
            "SELECT count(*) FROM blocked_writes WHERE event_id = ?",
            (response.event.id,),
        ).fetchone() == (1,)
        assert (
            phrase.casefold()
            not in repr(conn.execute("SELECT * FROM blocked_writes").fetchall()).casefold()
        )


@pytest.mark.parametrize("allow", [True, False])
@pytest.mark.anyio
async def test_consent_quarantines_retelling_and_signs_the_resolution(
    layla: str,
    allow: bool,
    web: WebSession,
) -> None:
    client, engine = web
    first = engine.forget(layla, dto.ForgetRequest(target="health_condition")).receipt
    response = await client.post(
        "/api/events",
        json={
            "subject": layla,
            "channel": "whatsapp",
            "text": "I take metformin",
        },
    )
    assert response.status_code == 200
    result = dto.EventResponse.model_validate(response.json())
    (pending,) = result.pending_consents
    assert pending.prompt is not None
    assert not result.claims
    assert "metformin" not in result.model_dump_json()
    assert "metformin" not in engine.graph(layla, dto.GraphQuery()).model_dump_json()
    assert "metformin" not in engine.inspector(layla, dto.InspectorQuery()).model_dump_json()
    confirmed = await client.post(
        f"/api/subjects/{layla}/consent/{pending.id}", json={"allow": allow}
    )
    assert confirmed.status_code == 200
    consent = dto.ConsentResponse.model_validate(confirmed.json())
    assert consent.status == ("allowed" if allow else "denied")
    assert consent.receipt_id is not None
    receipt = engine.receipt(consent.receipt_id)
    assert isinstance(receipt, dto.ForgetReceipt)
    assert receipt.operation == "consent"
    assert receipt.prev_receipt_hash == sha256(canonical_receipt(first, signed=True)).hexdigest()
    assert engine.verify_receipt(dto.VerifyReceiptRequest(receipt=receipt)).valid
    if allow:
        assert {row.value for row in engine.belief(layla, "health_condition").candidates} == {
            "metformin"
        }
        reimport = engine.ingest(
            dto.EventRequest(
                subject=layla,
                channel="crm_import",
                fields={"health_condition": "diabetic"},
            )
        )
        assert reimport.blocked_count == 1
    else:
        with pytest.raises(ResourceNotFound):
            engine.belief(layla, "health_condition")
    assert not engine.inspector(layla, dto.InspectorQuery()).pending_consents


def test_restrict_pauses_current_action_and_redacts_historical_receipt(
    engine: Engine,
    layla: str,
) -> None:
    fulfilment = dto.Purpose.FULFILMENT
    before = engine.chat_turn(
        dto.ChatTurnRequest(
            subject=layla,
            channel="whatsapp",
            text="Send my usual order",
            purpose=fulfilment,
            agents=[dto.Agent.SECOND_THOUGHT],
        )
    ).second_thought
    assert before is not None
    assert any(
        row.attribute in {"home_city", "delivery_address"} for row in before.receipt.relied_on
    )
    _import_fixture(
        engine,
        dto.EventRequest(
            subject=layla,
            channel="whatsapp",
            text="Schedule this fixture's next delivery.",
            purposes=[fulfilment],
            meta={
                "action": {
                    "id": "s5-restrict-plan",
                    "kind": "schedule_delivery",
                    "runs": [(engine.meta().now + timedelta(days=1)).isoformat()],
                }
            },
        ),
    )
    assert any(
        row.id == "s5-restrict-plan" and row.state == dto.ActionState.ACTIVE
        for row in engine.actions(layla).actions
    )
    result = engine.restrict(layla, dto.RestrictRequest(attribute="location", purpose=fulfilment))
    assert result.active
    assert "s5-restrict-plan" in result.graph_delta.paused_actions
    assert any(row.state == dto.ActionState.PAUSED for row in engine.actions(layla).actions)
    receipt = engine.receipt(before.receipt.id)
    assert isinstance(receipt, dto.RelianceReceipt)
    assert receipt.excluded.restricted > 0
    assert not receipt.relied_on
    assert not receipt.branches
    assert not receipt.premise_checks
    support = engine.inspector(layla, dto.InspectorQuery(purpose=dto.Purpose.SUPPORT))
    fulfil = engine.inspector(layla, dto.InspectorQuery(purpose=fulfilment))
    assert "location.city" in support.groups
    assert "location.city" not in fulfil.groups
    engine.lift_restriction(layla, result.restriction.id)
    assert "location.city" in engine.inspector(layla, dto.InspectorQuery(purpose=fulfilment)).groups
    assert engine.receipt(before.receipt.id) == before.receipt


def test_closure_erases_judgment_and_leaves_baseline_descendants(
    engine: Engine,
    layla: str,
) -> None:
    ledger = cast("LedgerEngine", engine)
    db = SQLiteDatabase(ledger.session_db_path())
    vault = SQLiteKeyVault(db, b64decode(os.environ["ST_MASTER_KEY"]))
    judgments = SQLiteJudgments(db, vault)
    judgment = dto.Judgment(
        id="synthetic-linked-judgment",
        hash="synthetic-input-hash",
        subject=layla,
        prompt="extract_claims@v1",
        model="offline",
        mode="offline",
        latency_ms=0,
        input_tokens=0,
        output_tokens=0,
        cost_usd=0,
        valid=True,
        repaired=False,
        fallback=False,
        recorded_at=engine.meta().now,
    )
    judgments.record(JudgmentRecord(judgment, "offline", b"zqjudgment", ("E05",)))
    assert ledger.judgments(layla).judgments == [judgment]
    request = dto.ForgetRequest(target="health_condition")
    assert engine.forget_preview(layla, request).judgments_deleted == 1
    receipt = engine.forget(layla, request).receipt
    assert receipt.erased.judgments_deleted == 1
    revoked = engine.inspector(layla, dto.InspectorQuery()).revoked
    assert any(
        row.category == "health.condition" and row.receipt_id == receipt.id for row in revoked
    )
    assert not ledger.judgments(layla).judgments
    judgments.record(JudgmentRecord(judgment, "offline", b"zqjudgment", ("E05",)))
    assert not ledger.judgments(layla).judgments
    with closing(sqlite3.connect(db.path.with_suffix(".baseline.db"))) as conn:
        ids = {row[0] for row in conn.execute("SELECT event_id FROM baseline_documents")}
    assert {"E05", "E06"} <= ids
    assert "E04" not in ids
    assert b"zqjudgment" not in db.path.read_bytes()


def test_master_key_rotation_rewraps_live_keys_and_preserves_tombstones(
    engine: Engine,
    layla: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine.forget(layla, dto.ForgetRequest(target="health_condition"))
    path = cast("LedgerEngine", engine).session_db_path()
    with closing(sqlite3.connect(path)) as conn:
        old = dict(conn.execute("SELECT dek_id, wrapped FROM deks"))
    assert old
    new = b64encode(token_bytes(32)).decode()
    monkeypatch.setenv("NEW_MASTER_KEY", new)
    assert main(["rotate-master-key"]) == 0
    with closing(sqlite3.connect(path)) as conn:
        current = dict(conn.execute("SELECT dek_id, wrapped FROM deks"))
    assert current.keys() == old.keys()
    assert all(current[key] != old[key] for key in old)
    monkeypatch.setenv("ST_MASTER_KEY", new)
    reopened = build_runtime("real").engine
    assert reopened is not None
    assert reopened.belief(layla, "home_city").candidates
    blocked = reopened.ingest(
        dto.EventRequest(subject=layla, channel="crm_import", text="Notes: diabetic")
    )
    assert blocked.blocked_count == 1


def _field_paths(payload: object, prefix: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    if isinstance(payload, dict) and payload:
        return [
            path for key, value in payload.items() for path in _field_paths(value, (*prefix, key))
        ]
    return [prefix]


@given(data=st.data())
@settings(
    max_examples=150,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
def test_signature_covers_every_top_level_field(
    engine: Engine,
    layla: str,
    data: st.DataObject,
    tmp_path: Path,
) -> None:
    path = tmp_path / "receipt-property.json"
    if not path.exists():
        path.write_text(
            engine.forget(
                layla,
                dto.ForgetRequest(
                    target="health_condition",
                    restrict_purpose=dto.Purpose.RECOMMENDATIONS,
                ),
            ).receipt.model_dump_json()
        )
    receipt = dto.ForgetReceipt.model_validate_json(path.read_bytes())
    payload = receipt.model_dump(mode="json", exclude={"signature"})
    route = data.draw(st.sampled_from(_field_paths(payload)))
    current = payload
    for component in route[:-1]:
        current = current[component]
    original = current[route[-1]]
    current[route[-1]] = None if original is not None else "synthetic-modification"
    mutated = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()
    assert mutated != canonical_receipt(receipt)
    assert not verify_signature(receipt.signer, mutated, receipt.signature)


def test_erasure_rolls_back_if_a_delete_fails(engine: Engine, layla: str) -> None:
    db = cast("LedgerEngine", engine).session_db_path()
    request = dto.ForgetRequest(target="health_condition")
    before = engine.forget_preview(layla, request)
    with closing(sqlite3.connect(db, autocommit=True)) as conn:
        conn.execute("""
            CREATE TRIGGER reject_claim_delete BEFORE DELETE ON claims
            WHEN OLD.attribute = 'health_condition'
            BEGIN SELECT RAISE(ABORT, 'synthetic rollback'); END
        """)
        with pytest.raises(sqlite3.IntegrityError, match="synthetic rollback"):
            engine.forget(layla, request)
        assert not conn.execute("SELECT 1 FROM tombstones").fetchall()
        assert not conn.execute("SELECT 1 FROM receipts").fetchall()
        conn.execute("DROP TRIGGER reject_claim_delete")
    assert engine.forget_preview(layla, request) == before
    assert engine.belief(layla, "health_condition").candidates
    assert engine.forget(layla, request).receipt.erased == before.counts.model_copy(
        update={"fts_rebuilt": True},
    )


def test_committed_erasure_recovers_hygiene_and_receipt_after_interrupt(
    engine: Engine,
    layla: str,
) -> None:
    db = cast("LedgerEngine", engine).session_db_path()
    request = dto.ForgetRequest(target="health_condition")
    with closing(sqlite3.connect(db, autocommit=True)) as conn:
        conn.execute("""
            CREATE TRIGGER reject_receipt_signing BEFORE UPDATE ON receipts
            WHEN NEW.signature <> ''
            BEGIN SELECT RAISE(ABORT, 'synthetic signing interrupt'); END
        """)
        with pytest.raises(sqlite3.IntegrityError, match="synthetic signing interrupt"):
            engine.forget(layla, request)
        (id,) = conn.execute("SELECT receipt_id FROM receipts WHERE kind = 'pending'").fetchone()
        conn.execute("DROP TRIGGER reject_receipt_signing")
    recovered = build_runtime("real").engine
    assert recovered is not None
    receipt = recovered.receipt(id)
    assert isinstance(receipt, dto.ForgetReceipt)
    assert receipt.hygiene.vacuumed
    assert receipt.hygiene.storage_hits is None
    assert recovered.verify_receipt(dto.VerifyReceiptRequest(receipt=receipt)).valid
    with pytest.raises(ResourceNotFound):
        recovered.belief(layla, "health_condition")


def test_forget_erases_reliance_receipt_and_sanitizes_paused_action(
    engine: Engine, layla: str
) -> None:
    sentinel = "zqaddresssentinel"
    purpose = dto.Purpose.FULFILMENT
    actual = engine.chat_turn(
        dto.ChatTurnRequest(
            subject=layla,
            channel="whatsapp",
            text=f"My new address is Building 89 {sentinel}",
            purpose=purpose,
            agents=[dto.Agent.SECOND_THOUGHT],
        )
    ).second_thought
    assert actual is not None
    assert sentinel in actual.receipt.model_dump_json()
    result = engine.forget(layla, dto.ForgetRequest(target="delivery_address"))
    assert result.receipt.erased.decisions_shredded >= 1
    assert result.receipt.erased.actions_paused >= 1
    with pytest.raises(ResourceNotFound):
        engine.receipt(actual.receipt.id)
    outputs = (
        engine.actions(layla).model_dump_json(),
        engine.graph(layla, dto.GraphQuery()).model_dump_json(),
        engine.inspector(layla, dto.InspectorQuery()).model_dump_json(),
        result.model_dump_json(),
    )
    assert all(sentinel not in output for output in outputs)
    assert all(
        sentinel.encode() not in data
        for data in _contents(cast("LedgerEngine", engine).session_db_path())
    )


def test_combined_preview_counts_actions_paused_by_the_restriction(
    engine: Engine, layla: str
) -> None:
    purpose = dto.Purpose.FULFILMENT
    _import_fixture(
        engine,
        dto.EventRequest(
            subject=layla,
            channel="whatsapp",
            text="Schedule this fixture's next delivery.",
            purposes=[purpose],
            meta={
                "action": {
                    "id": "s5-combined-plan",
                    "kind": "schedule_delivery",
                    "runs": [(engine.meta().now + timedelta(days=1)).isoformat()],
                }
            },
        ),
    )
    request = dto.ForgetRequest(
        target="health_condition",
        restrict_target="location",
        restrict_purpose=purpose,
    )
    preview = engine.forget_preview(layla, request)
    assert "s5-combined-plan" in preview.paused_actions
    actual = engine.forget(layla, request)
    assert actual.graph_delta.paused_actions == preview.paused_actions
    assert actual.receipt.erased.actions_paused == preview.counts.actions_paused


# This synthetic seed gives the retained preferred-language HMAC a T2D byte sequence.
@pytest.mark.parametrize(
    "master_key",
    [sha256(b"opaque-scan-collision-fixture" + (348_281).to_bytes(4)).digest()],
    ids=["opaque-hmac"],
)
@pytest.mark.parametrize("source", ["opaque-only", "metadata", "sealed-event"])
def test_storage_scan_distinguishes_opaque_hmac_matches_from_plaintext(
    engine: Engine, layla: str, source: str
) -> None:
    db = cast("LedgerEngine", engine).session_db_path()
    with closing(sqlite3.connect(db)) as conn, conn:
        claim_id, digest = conn.execute(
            "SELECT claim_id, value_key FROM claims WHERE subject_id = ? AND attribute = ?",
            (layla, "preferred_language"),
        ).fetchone()
        assert b"t2d" in digest.lower()
        if source == "metadata":
            # Put a clear-text hit in the same row as the opaque hit.
            conn.execute("UPDATE claims SET extractor = 'T2D' WHERE claim_id = ?", (claim_id,))
    if source == "sealed-event":
        _import_fixture(
            engine,
            dto.EventRequest(
                subject=layla,
                channel="agent_reply",
                who="T2D synthetic speaker",
                text="A synthetic reply.",
            ),
        )

    receipt = engine.forget(layla, dto.ForgetRequest(target="health_condition")).receipt
    assert receipt.hygiene.storage_hits == int(source != "opaque-only")
    assert receipt.leak_probe.leaked == 0
    assert receipt.leak_probe.status == ("passed" if source == "opaque-only" else "failed")
    assert engine.verify_receipt(dto.VerifyReceiptRequest(receipt=receipt)).valid
    database, wal = _contents(db)
    # The digest survives in the claim, its index, and the belief projection.
    assert database.count(digest) == 3
    assert b"diabet" not in (database + wal).lower()


def test_positive_storage_scan_fails_even_without_a_probe_catalogue(runtime: Runtime) -> None:
    engine = cast("LedgerEngine", runtime.engine)
    subject, sentinel = "C-scan-name", "zqnonhealth"
    _import_fixture(
        engine,
        dto.EventRequest(
            subject=subject,
            channel="whatsapp",
            fields={"preferred_name": sentinel, "preferred_language": "en"},
        ),
    )
    with closing(sqlite3.connect(engine.session_db_path())) as conn, conn:
        conn.execute(
            "UPDATE claims SET extractor = ? WHERE subject_id = ? AND attribute = ?",
            (sentinel, subject, "preferred_language"),
        )
    receipt = engine.forget(subject, dto.ForgetRequest(target="preferred_name")).receipt
    assert receipt.hygiene.storage_hits == 1
    assert receipt.leak_probe.storage_hits == 1
    assert receipt.leak_probe.total == 0
    assert receipt.leak_probe.status == "failed"


@pytest.mark.parametrize("event", ["E04", "E11"])
def test_event_forget_counts_match_observed_belief_changes(
    engine: Engine, layla: str, event: str
) -> None:
    def beliefs() -> dict[str, dto.Belief]:
        return {
            row.id: row
            for group in engine.inspector(layla, dto.InspectorQuery()).groups.values()
            for row in group
        }

    before = beliefs()
    request = dto.ForgetRequest(kind="event", target=event)
    preview = engine.forget_preview(layla, request)
    receipt = engine.forget(layla, request).receipt
    after = beliefs()
    removed = before.keys() - after.keys()
    recomputed = {key for key, row in after.items() if key in before and row != before[key]}
    if event == "E11":
        restored = {"delivery_address", "nearest_branch", "timezone", "currency"}
        assert restored == {
            before[key].attribute
            for key in recomputed
            if before[key].state == dto.BeliefState.STALE
            and after[key].state != dto.BeliefState.STALE
        }
        assert "D-1042" in preview.paused_actions
    assert {before[key].attribute for key in removed | recomputed} <= set(
        preview.affected_attributes
    )
    assert preview.counts.beliefs_revoked == receipt.erased.beliefs_revoked == len(removed)
    assert preview.counts.beliefs_recomputed == receipt.erased.beliefs_recomputed == len(recomputed)


def test_preview_tracks_action_causes_in_older_revisions(engine: Engine, layla: str) -> None:
    for event_id in ("action-old-cause", "action-latest-cause"):
        now = engine.meta().now + timedelta(seconds=1)
        engine.clock(dto.ClockRequest(now=now))
        _import_fixture(
            engine,
            dto.EventRequest(
                event_id=event_id,
                subject=layla,
                channel="whatsapp",
                text="Schedule an audited delivery.",
                purposes=[dto.Purpose.FULFILMENT],
                meta={"action": {"id": "D-audit-history", "kind": "schedule_delivery", "runs": []}},
            ),
        )
    request = dto.ForgetRequest(kind="event", target="action-old-cause")
    preview = engine.forget_preview(layla, request)
    assert "D-audit-history" in preview.paused_actions
    receipt = engine.forget(layla, request).receipt
    assert receipt.erased.actions_paused == preview.counts.actions_paused
    action = next(row for row in engine.actions(layla).actions if row.id == "D-audit-history")
    assert action.state == dto.ActionState.PAUSED


def test_purpose_retention_expires_a_phone_after_partial_erasure(runtime: Runtime) -> None:
    subject = "C-redacted-retention"
    phone = "+1 202 555 0142"
    ledger = runtime.engine_for_session("55" * 16)
    control = runtime.engine_for_session("56" * 16)
    start = ledger.meta().now
    for engine in (ledger, control):
        _import_fixture(
            engine,
            dto.EventRequest(
                subject=subject,
                event_id="analytics-capture",
                channel="whatsapp",
                purposes=[dto.Purpose.ANALYTICS],
                fields={"preferred_name": "ZQ Synthetic", "phone_number": phone},
            ),
        )
        engine.clock(dto.ClockRequest(now=start + timedelta(days=2)))

    receipt = ledger.forget(subject, dto.ForgetRequest(target="preferred_name")).receipt
    assert receipt.erased.siblings_redacted == 1
    query = dto.InspectorQuery()
    for engine in (ledger, control):
        engine.clock(dto.ClockRequest(now=start + timedelta(days=29)))
        assert phone in engine.inspector(subject, query).model_dump_json()
        engine.clock(dto.ClockRequest(now=start + timedelta(days=31)))

    control_inspector = control.inspector(subject, query)
    inspector = ledger.inspector(subject, query)
    assert phone not in control_inspector.model_dump_json()
    assert phone not in inspector.model_dump_json()
    assert inspector.groups == control_inspector.groups
    for engine, snapshot in ((ledger, inspector), (control, control_inspector)):
        receipts = [engine.receipt(row.receipt_id) for row in snapshot.revoked]
        (expiry,) = [
            row
            for row in receipts
            if isinstance(row, dto.ForgetReceipt) and row.request.kind == "retention"
        ]
        assert expiry.request.target == "purpose:analytics"
        assert expiry.erased.claims_deleted == (1 if engine is ledger else 2)
        assert engine.verify_receipt(dto.VerifyReceiptRequest(receipt=expiry)).valid
        engine.clock(dto.ClockRequest(advance_seconds=1))
        assert engine.inspector(subject, query).revoked == snapshot.revoked


@pytest.fixture
def offline_engine(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, master_key: bytes, scenarios: ScenarioSet
) -> Iterator[LedgerEngine]:
    monkeypatch.setenv("LLM_MODE", "offline")
    monkeypatch.setenv("DEMO_NOW", scenarios.demo_now.isoformat())
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ST_MASTER_KEY", b64encode(master_key).decode())
    runtime = build_runtime("real")
    try:
        assert isinstance(runtime.engine, LedgerEngine)
        yield runtime.engine
    finally:
        runtime.close()


_LONG_DIAGNOSIS = "synthetic alpha beta gamma syndrome"


@pytest.mark.parametrize("sealed_copy", ["none", "same-subject", "derived", "independent"])
def test_five_word_diagnosis_is_removed_and_any_sealed_copy_fails_the_signed_report(
    offline_engine: LedgerEngine, sealed_copy: str
) -> None:
    engine, subject = offline_engine, "C-long-diagnosis"
    request = dto.EventRequest(
        subject=subject,
        channel="whatsapp",
        verified=True,
        purposes=[dto.Purpose.SUPPORT],
        fields={
            "health_condition": _LONG_DIAGNOSIS,
            "dietary_restriction": f"Low sugar because I have {_LONG_DIAGNOSIS.upper()}",
            "preferred_language": "en",
        },
    )
    (event,) = engine.import_events([EventImport(request, engine.meta().now)]).results
    (diet,) = (claim for claim in event.claims if claim.attribute == "dietary_restriction")
    search = SearchRequest(subject, dto.Purpose.SUPPORT, _LONG_DIAGNOSIS)
    assert diet.id in {hit.id for hit in run(engine.search(search)).hits}
    if sealed_copy != "none":
        _import_fixture(
            engine,
            dto.EventRequest(
                subject="C-independent-diagnosis",
                channel="whatsapp",
                fields={"health_condition": _LONG_DIAGNOSIS},
            ),
        )
        _import_fixture(
            engine,
            dto.EventRequest(
                subject=subject,
                channel="whatsapp",
                event_id="synthetic-storage-parent",
                text="A synthetic message that survives erasure.",
            ),
        )
        # A speaker label is sealed with its event and survives the payload-text scrub.
        _import_fixture(
            engine,
            dto.EventRequest(
                event_id="synthetic-storage-copy",
                subject=subject if sealed_copy == "same-subject" else "C-storage-control",
                channel="agent_reply",
                who=f"Synthetic note: {_LONG_DIAGNOSIS.upper().replace(' ', '  ')}.",
                text="A synthetic reply.",
            ),
        )
        if sealed_copy == "derived":
            # Inject a stored cross-subject link to exercise the verifier's provenance scope.
            with closing(sqlite3.connect(engine.session_db_path())) as conn, conn:
                conn.execute(
                    """INSERT INTO event_links VALUES
                    ('synthetic-storage-copy', 'synthetic-storage-parent', 'reply_to')"""
                )

    receipt = engine.forget(subject, dto.ForgetRequest(target="health_condition")).receipt
    assert engine.verify_receipt(dto.VerifyReceiptRequest(receipt=receipt)).valid
    assert receipt.leak_probe.positive_control >= 8
    assert any("hmac" in row.positive_control_detectors for row in receipt.leak_probe.probes)
    assert receipt.leak_probe.leaked == 0
    in_scope = sealed_copy in {"same-subject", "derived"}
    assert receipt.hygiene.storage_hits == receipt.leak_probe.storage_hits == int(in_scope)
    assert receipt.leak_probe.status == ("failed" if in_scope else "passed")
    assert isinstance(receipt.erased, dto.ErasureCounts)
    assert receipt.erased.siblings_shredded == 1
    assert (
        _LONG_DIAGNOSIS
        not in engine.inspector(subject, dto.InspectorQuery()).model_dump_json().casefold()
    )
    assert (
        _LONG_DIAGNOSIS not in engine.graph(subject, dto.GraphQuery()).model_dump_json().casefold()
    )
    assert _LONG_DIAGNOSIS not in receipt.model_dump_json().casefold()
    assert diet.id not in {hit.id for hit in run(engine.search(search)).hits}
    assert [row.value for row in engine.belief(subject, "preferred_language").candidates] == ["en"]


@pytest.mark.parametrize(
    ("diagnosis", "restatement"),
    [("diabetes", "diabetes"), (_LONG_DIAGNOSIS, _LONG_DIAGNOSIS), ("zqcondition", "metformin")],
    ids=["diabetes", "five-word-fingerprint", "lexicon-only"],
)
def test_screened_crm_import_drops_restating_sibling_but_preserves_language(
    offline_engine: LedgerEngine, diagnosis: str, restatement: str
) -> None:
    engine, subject = offline_engine, "C-screened-crm"
    _import_fixture(
        engine,
        dto.EventRequest(
            subject=subject, channel="whatsapp", fields={"health_condition": diagnosis}
        ),
    )
    engine.forget(subject, dto.ForgetRequest(target="health_condition"))

    result = engine.ingest_batch(
        dto.BatchEventRequest(
            events=[
                dto.EventRequest(
                    subject=subject,
                    channel="crm_import",
                    purposes=[dto.Purpose.SUPPORT],
                    fields={
                        "health_condition": diagnosis,
                        "dietary_restriction": f"Low sugar because I have {restatement}",
                        "preferred_language": "en",
                    },
                )
            ]
        )
    )
    (event,) = result.results
    assert result.blocked_count == 1
    assert event.event.status == "shredded"
    assert [(claim.attribute, claim.value) for claim in event.claims] == [
        ("preferred_language", "en")
    ]
    graph = engine.graph(subject, dto.GraphQuery())
    assert [node.data.claim.id for node in graph.nodes if node.data.claim] == [event.claims[0].id]
    for surface in (result, engine.inspector(subject, dto.InspectorQuery()), graph):
        assert restatement not in surface.model_dump_json().casefold()
    hits = run(engine.search(SearchRequest(subject, dto.Purpose.SUPPORT, restatement))).hits
    assert {hit.id for hit in hits} <= {event.claims[0].id}
    assert [row.value for row in engine.belief(subject, "preferred_language").candidates] == ["en"]


def test_health_erasure_shreds_a_restatement_preserved_by_earlier_name_erasure(
    offline_engine: LedgerEngine,
) -> None:
    engine, subject = offline_engine, "C-sequential-erasure"
    _import_fixture(
        engine,
        dto.EventRequest(
            subject=subject,
            event_id="mixed-name-and-health",
            channel="whatsapp",
            verified=True,
            purposes=[dto.Purpose.SUPPORT],
            fields={
                "preferred_name": "zqtestname",
                "health_condition": "diabetes",
                "dietary_restriction": "Low sugar because I have diabetes",
            },
        ),
    )
    first = engine.forget(subject, dto.ForgetRequest(target="preferred_name")).receipt
    assert first.erased.siblings_redacted == 2
    claims = {
        claim.attribute: claim
        for node in engine.graph(subject, dto.GraphQuery()).nodes
        if (claim := node.data.claim) is not None
    }
    diet, health = claims["dietary_restriction"], claims["health_condition"]
    assert len({diet.event_id, health.event_id, "mixed-name-and-health"}) == 3
    search = SearchRequest(subject, dto.Purpose.SUPPORT, "diabetes")
    assert diet.id in {hit.id for hit in run(engine.search(search)).hits}

    request = dto.ForgetRequest(target="health_condition")
    preview = engine.forget_preview(subject, request)
    receipt = engine.forget(subject, request).receipt
    assert receipt.erased == preview.counts.model_copy(update={"fts_rebuilt": True})
    assert receipt.erased.claims_deleted == 2
    assert isinstance(receipt.erased, dto.ErasureCounts)
    assert receipt.erased.siblings_shredded == 1
    assert receipt.hygiene.storage_hits == 0
    assert receipt.leak_probe.status == "passed"
    assert engine.verify_receipt(dto.VerifyReceiptRequest(receipt=receipt)).valid
    for surface in (
        engine.inspector(subject, dto.InspectorQuery()),
        engine.graph(subject, dto.GraphQuery()),
    ):
        assert "diabetes" not in surface.model_dump_json().casefold()
    assert not run(engine.search(search)).hits
