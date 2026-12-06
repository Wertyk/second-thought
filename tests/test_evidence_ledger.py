"""S1 checks through the ledger, extractor boundary, CLI and HTTP entry points."""

import asyncio
import sqlite3
import subprocess
import sys
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path
from secrets import token_bytes
from typing import override

import httpx
import pytest
from cryptography.exceptions import InvalidTag
from hypothesis import given
from hypothesis import strategies as st

from second_thought.application import dto
from second_thought.application.ports.storage import ClaimCandidate
from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.application.use_cases.ingest_event import IngestEvent
from second_thought.application.use_cases.ledger_engine import LedgerEngine, SimClock
from second_thought.bootstrap import build_runtime
from second_thought.domain.services.provenance import (
    ClaimOrigin,
    ClaimSlot,
    describe_source,
    provenance_for,
)
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.crypto.master_key import load_master_key
from second_thought.infrastructure.llm.offline_rules import OfflineRules
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.registry.scenarios import load_scenarios
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, to_millis
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger
from second_thought.interfaces.http.app import create_app

NOW = datetime.fromisoformat("2026-12-06T09:00:00+03:00")
OBSERVED = datetime.fromisoformat("2026-11-28T14:02:00+03:00")


def _ingest(
    database: SQLiteDatabase, vault: SQLiteKeyVault, extractor: OfflineRules | None = None
) -> IngestEvent:
    registry = load_registry()
    return IngestEvent(
        SQLiteLedger(database, vault),
        database,
        vault,
        extractor or OfflineRules(registry),
        clock=SimClock(NOW),
        registry=registry,
    )


def _event(
    event_id: str, *, subject: str = "C-test", channel: str = "whatsapp", who: str = "customer"
) -> dto.EventRequest:
    return dto.EventRequest(
        event_id=event_id,
        subject=subject,
        channel=channel,
        who=who,
        fields={"home_city": "Riyadh"},
        observed_at=OBSERVED,
    )


@pytest.fixture
def database(tmp_path: Path) -> SQLiteDatabase:
    return SQLiteDatabase(tmp_path / "ledger.sqlite")


@pytest.fixture
def vault(database: SQLiteDatabase) -> SQLiteKeyVault:
    return SQLiteKeyVault(database, token_bytes(32))


def test_schema_pragmas_and_event_shredding(
    database: SQLiteDatabase, vault: SQLiteKeyVault
) -> None:
    request = _event("test-event").model_copy(update={"idempotency_key": "idempotent-test"})
    ingest = _ingest(database, vault)
    ingest.execute(request)
    required = [
        "events",
        "event_links",
        "claims",
        "claim_premises",
        "subject_keys",
        "deks",
        "beliefs",
        "belief_events",
        "invalidations",
        "graph_edges",
        "actions",
        "action_uses",
        "decisions",
        "decision_uses",
        "source_reliability",
        "outcomes",
        "tombstones",
        "restrictions",
        "consent_requests",
        "blocked_writes",
        "receipts",
        "llm_judgments",
        "judgment_inputs",
        "embeddings",
        "meta",
    ]
    with database.connection() as conn:
        tables = {
            row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert set(required) <= tables
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA secure_delete").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        row = conn.execute("SELECT * FROM events").fetchone()
        with pytest.raises(sqlite3.IntegrityError, match="provenance is immutable"):
            conn.execute("UPDATE events SET channel='email', observed_at=0")
        with pytest.raises(sqlite3.IntegrityError, match="provenance is immutable"):
            conn.execute("UPDATE events SET recorded_at=0")
        with pytest.raises(sqlite3.IntegrityError, match="can only be shredded"):
            conn.execute("DELETE FROM events")
        with pytest.raises(sqlite3.IntegrityError, match="already exists"):
            conn.execute("INSERT OR REPLACE INTO events SELECT * FROM events")
        with pytest.raises(sqlite3.IntegrityError, match="invalid event update"):
            conn.execute("UPDATE events SET payload_ct = x'0000'")

    ledger = SQLiteLedger(database, vault)
    ledger.clear_payload("test-event", receipt_id="receipt-test", shredded_at=NOW)
    ledger.clear_payload("test-event", receipt_id="receipt-retry", shredded_at=NOW)
    with database.connection() as conn:
        shredded = conn.execute("SELECT * FROM events").fetchone()
        assert shredded["status"] == "shredded"
        assert shredded["payload_ct"] is None
        assert shredded["shredded_at"] == to_millis(NOW)
        assert shredded["shred_receipt_id"] == "receipt-test"
        assert shredded["observed_at"] == row["observed_at"]
        assert shredded["payload_dek"] == ""
        assert conn.execute("SELECT count(*) FROM deks").fetchone()[0] == 1

    with pytest.raises(KeyError, match="Record key is unavailable"):
        vault.open(
            "C-test",
            row["payload_dek"],
            {"payload_ct": row["payload_ct"]},
            table="events",
            record_id="test-event",
        )
    assert ingest.execute(request).event.status == "shredded"
    assert ingest.execute(request).event.text is None


def test_key_vault_authenticates_ciphertexts_and_coordinates(
    database: SQLiteDatabase, vault: SQLiteKeyVault
) -> None:
    columns = {"value_ct": b"zqabcdef", "quote_ct": b"zqbcdefg"}
    record = vault.seal("C-test", "record", columns, table="claims")
    sibling = vault.seal("C-test", "sibling", columns, table="claims")
    assert record.ciphertexts != sibling.ciphertexts
    assert (
        vault.open("C-test", record.dek_id, record.ciphertexts, table="claims", record_id="record")
        == columns
    )

    value_ct = record.ciphertexts["value_ct"]
    with pytest.raises(InvalidTag):
        vault.open(
            "C-test",
            record.dek_id,
            {"value_ct": value_ct[:-1] + bytes([value_ct[-1] ^ 1])},
            table="claims",
            record_id="record",
        )
    with pytest.raises(InvalidTag):
        vault.open("C-test", record.dek_id, record.ciphertexts, table="events", record_id="record")
    with pytest.raises(InvalidTag):
        vault.open("C-test", record.dek_id, record.ciphertexts, table="claims", record_id="sibling")
    with pytest.raises(InvalidTag):
        vault.open(
            "C-test",
            record.dek_id,
            {"value_ct": record.ciphertexts["quote_ct"]},
            table="claims",
            record_id="record",
        )
    with pytest.raises(KeyError, match="Record key is unavailable"):
        vault.open("C-other", record.dek_id, record.ciphertexts, table="claims", record_id="record")

    with database.connection() as conn:
        conn.execute("DELETE FROM deks WHERE dek_id = ?", (record.dek_id,))
    with pytest.raises(KeyError, match="Record key is unavailable"):
        vault.open("C-test", record.dek_id, record.ciphertexts, table="claims", record_id="record")
    assert (
        vault.open(
            "C-test", sibling.dek_id, sibling.ciphertexts, table="claims", record_id="sibling"
        )
        == columns
    )


def test_empty_master_key_uses_one_private_development_file(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    dev_path = tmp_path / "var" / "dev_master.key"
    with ThreadPoolExecutor(max_workers=2) as workers:
        keys = list(workers.map(lambda _: load_master_key("", dev_path), range(2)))
    assert keys[0] == keys[1] == dev_path.read_bytes()
    assert len(keys[0]) == 32
    assert dev_path.stat().st_mode & 0o777 == 0o600
    assert "Using the local development master key" in caplog.text
    with pytest.raises(ValueError, match="base64-encoded 32-byte key"):
        load_master_key("malformed", dev_path)


def test_value_keys_are_stable_across_normalizations_and_bound_to_subject_and_attribute(
    database: SQLiteDatabase, vault: SQLiteKeyVault
) -> None:
    ingest = _ingest(database, vault)
    for event_id, subject, fields in (
        ("A", "A", {"home_city": "Ar Riyad", "preferred_name": "Riyadh"}),
        ("B", "A", {"home_city": "  RIYADH "}),
        ("C", "B", {"home_city": "Riyadh"}),
    ):
        ingest.execute(
            dto.EventRequest(event_id=event_id, subject=subject, channel="email", fields=fields)
        )
    with database.connection() as conn:
        keys = {
            (row["event_id"], row["attribute"]): row["value_key"]
            for row in conn.execute("SELECT event_id, attribute, value_key FROM claims")
        }
    assert keys["A", "home_city"] == keys["B", "home_city"]
    assert keys["A", "home_city"] != keys["A", "preferred_name"]
    assert keys["A", "home_city"] != keys["C", "home_city"]


def test_address_keys_use_aliases_and_keep_street_and_unit_identity(
    database: SQLiteDatabase, vault: SQLiteKeyVault
) -> None:
    ingest = _ingest(database, vault)
    spelled_out = "Al Olaya, King Fahd Road, Building 12, Apartment 4"
    other_street = "Al Olaya, King Salman Rd, Bldg 12, Apt 4"
    other_unit = "Al Olaya, King Fahd Rd, Bldg 12, Apt 5"
    text = "Please always deliver to my flat in AL OLAYA, Bldg. 12; Apt. 4. Call ahead."
    request = dto.EventRequest(
        event_id="short-address",
        subject="C-address",
        channel="whatsapp",
        text=text,
    )
    (short,) = ingest.execute(request).claims
    assert short.value == "Al Olaya, King Fahd Rd, Bldg 12, Apt 4"

    for event_id, value in (("full", spelled_out), ("street", other_street), ("unit", other_unit)):
        ingest.execute(
            dto.EventRequest(
                event_id=event_id,
                subject="C-address",
                channel="crm_import",
                fields={"delivery_address": value},
            )
        )
    with database.connection() as conn:
        keys = dict(conn.execute("SELECT event_id, value_key FROM claims"))
    assert keys["short-address"] == keys["full"]
    assert len({keys["full"], keys["street"], keys["unit"]}) == 3


def _assert_scenarios(connection: sqlite3.Connection) -> None:
    scenarios = load_scenarios()
    assert connection.execute("SELECT count(*) FROM events WHERE status='extracted'").fetchone()[
        0
    ] == len(scenarios.events)
    assert connection.execute("SELECT subject_id FROM events WHERE event_id='H03'").fetchone() == (
        None,
    )
    assert connection.execute("SELECT count(*) FROM claims WHERE event_id='H03'").fetchone() == (0,)
    provenance = {
        event: (root, kind, basis, observed)
        for event, root, kind, basis, observed in connection.execute(
            """SELECT event_id, root_id, root_kind, basis, observed_at FROM claims
            WHERE (subject_id='C-1001' AND attribute IN ('loyalty_tier', 'dietary_restriction')) OR
                (subject_id='C-1002' AND attribute='loyalty_tier') OR
                (event_id='H01' AND attribute='home_city')"""
        )
    }
    echo_time = to_millis(OBSERVED)
    assert [provenance[event] for event in ("E13", "E14", "E15", "E16", "E17")] == [
        ("self:C-1001", "self", basis, echo_time)
        for basis in ("stated", "hearsay", "restated", "restated", "inferred")
    ]
    assert provenance["O02"][:3] == ("sor:loyalty", "sor", "system_record")
    assert provenance["O03"][:3] == ("sor:billing", "sor", "system_record")
    assert provenance["H01"][:3] == ("sor:crm", "sor", "system_record")
    assert provenance["E05"] == ("self:C-1001", "self", "inferred", provenance["E04"][3])
    assert provenance["E06"] == ("self:C-1001", "self", "restated", provenance["E04"][3])
    assert connection.execute(
        """SELECT count(*), count(DISTINCT value_key), count(DISTINCT root_id)
        FROM claims WHERE subject_id='C-1001' AND attribute='loyalty_tier'"""
    ).fetchone() == (5, 1, 1)
    assert list(
        connection.execute(
            """SELECT child.event_id, parent.event_id FROM claims child
        JOIN claims parent ON child.parent_claim_id = parent.claim_id
        WHERE child.event_id IN ('E16', 'E17') ORDER BY child.event_id"""
        )
    ) == [("E16", "E15"), ("E17", "E16")]
    assert connection.execute(
        "SELECT count(*) FROM claims WHERE event_id='E05' AND attribute='health_condition'"
    ).fetchone() == (0,)
    assert connection.execute(
        "SELECT basis, future_dated FROM claims WHERE event_id='E11' AND attribute='home_city'"
    ).fetchone() == ("intent", 1)


@pytest.fixture
def runtime_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEMO_NOW", NOW.isoformat())
    monkeypatch.setenv("ST_MASTER_KEY", b64encode(token_bytes(32)).decode())
    return tmp_path / "sessions" / "default.st.db"


def test_seed_cli_persists_scenarios_and_reuses_event_ids(runtime_path: Path) -> None:
    for _ in range(2):
        result = subprocess.run(
            [Path(sys.executable).with_name("second-thought"), "seed"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert "Seeded 28 events" in result.stdout
    with closing(sqlite3.connect(runtime_path)) as conn:
        _assert_scenarios(conn)
        expected = {
            entry.request.event_id: to_millis(entry.recorded_at)
            for entry in load_scenarios().imports
        }
        assert dict(conn.execute("SELECT event_id, recorded_at FROM events")) == expected
        claim_times = set(conn.execute("SELECT DISTINCT event_id, recorded_at FROM claims"))
        assert claim_times <= expected.items()
        assert ("E16", expected["E16"]) in claim_times

        assert (
            conn.execute("SELECT count(*) FROM deks").fetchone()[0]
            == conn.execute(
                """SELECT (SELECT count(*) FROM events) + (SELECT count(*) FROM claims)
                + (SELECT count(*) FROM action_revisions) + (SELECT count(*) FROM sor_snapshots)"""
            ).fetchone()[0]
        )


@pytest.mark.usefixtures("runtime_path")
def test_real_http_copies_seed_and_does_not_allow_trusted_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_MODE", "offline")
    runtime = build_runtime("real")

    async def verify() -> None:
        transport = httpx.ASGITransport(app=create_app(runtime=runtime))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            event = load_scenarios().events[0]
            seed = event.model_dump(mode="json")
            denied = await client.post(
                "/api/events", json={**seed, "recorded_at": seed["observed_at"]}
            )
            assert denied.status_code == 422
            duplicate = await client.post("/api/events", json=seed)
            assert duplicate.status_code == 200
            assert (
                dto.EventResponse.model_validate(duplicate.json()).event.recorded_at
                == load_scenarios().imports[0].recorded_at
            )
            sid = client.cookies["st_sid"].split(".")[0]
            engine = runtime.engine_for_session(sid)
            assert isinstance(engine, LedgerEngine)
            with closing(sqlite3.connect(engine.session_db_path())) as conn:
                _assert_scenarios(conn)

            seed["event_id"] = "visitor-note"
            seed["meta"]["recorded_at"] = seed["observed_at"]
            added = await client.post("/api/events", json=seed)
            assert added.status_code == 200
            parsed = dto.EventResponse.model_validate(added.json())
            assert parsed.event.id == "visitor-note"
            assert parsed.event.recorded_at == NOW

    try:
        asyncio.run(verify())
    finally:
        runtime.close()


def test_crm_writeback_log_matches_slot_value_subject_and_write_time(
    database: SQLiteDatabase, vault: SQLiteKeyVault
) -> None:
    ingest = _ingest(database, vault)
    parent = ingest.execute(_event("origin")).claims[0]
    synced_at = NOW
    with database.connection() as conn:
        conn.execute(
            """INSERT INTO actions(action_id, subject_id, type, status, executed_at)
            VALUES ('writeback', 'C-test', 'crm_writeback', 'executed', ?)""",
            (to_millis(synced_at),),
        )
        conn.execute(
            """INSERT INTO action_uses(action_id, claim_id, value_key)
            SELECT 'writeback', claim_id, value_key FROM claims WHERE claim_id = ?""",
            (parent.id,),
        )
    request = _event("sync", channel="crm_import", who="system:crm").model_copy(
        update={"observed_at": synced_at, "fields": {"home_city": "Ar Riyad", "currency": "SAR"}}
    )
    claims = {claim.attribute: claim for claim in ingest.execute(request).claims}
    assert claims["home_city"].basis == "restated"
    assert claims["home_city"].root_id == parent.root_id
    assert claims["home_city"].observed_at == parent.observed_at
    assert claims["currency"].root_id == "sor:crm"
    with database.connection() as conn:
        linked = conn.execute(
            "SELECT parent_event_id, rel FROM event_links WHERE child_event_id = 'sync'"
        ).fetchone()
        assert tuple(linked) == ("origin", "writeback_of")
    other = request.model_copy(update={"event_id": "other", "subject": "C-other"})
    assert {claim.root_id for claim in ingest.execute(other).claims} == {"sor:crm"}
    old = request.model_copy(update={"event_id": "old", "observed_at": OBSERVED})
    assert {claim.root_id for claim in ingest.execute(old).claims} == {"sor:crm"}


def test_inference_picks_strongest_premise_and_keeps_all_premise_links(
    database: SQLiteDatabase, vault: SQLiteKeyVault
) -> None:
    ingest = _ingest(database, vault)
    customer = ingest.execute(_event("customer", channel="email")).claims[0]
    verified = ingest.execute(
        _event("verified", channel="verification", who="tool:address_check").model_copy(
            update={"verification": "system"}
        )
    ).claims[0]
    operator = ingest.execute(
        _event("operator", channel="operator_note", who="operator:sara")
    ).claims[0]
    assert (operator.root_id, operator.basis) == ("op:sara", "stated")
    assert (verified.root_id, verified.basis) == ("verify:address_check", "verified")

    authoritative = ingest.execute(_event("crm", channel="crm_import", who="system:crm")).claims[0]
    inference = _event("infer", channel="agent_inference").model_copy(
        update={
            "fields": {"currency": "SAR"},
            "derived_from": ["customer", "crm"],
            "observed_at": NOW,
        }
    )
    claim = ingest.execute(inference).claims[0]
    assert (claim.root_id, claim.basis, claim.observed_at) == ("sor:crm", "inferred", OBSERVED)
    with database.connection() as conn:
        assert {
            row[0]
            for row in conn.execute(
                "SELECT premise_claim_id FROM claim_premises WHERE claim_id = ?", (claim.id,)
            )
        } == {authoritative.id, customer.id}

    restatement = _event("summary", channel="handoff_note").model_copy(
        update={"fields": {"home_city": "Dubai"}, "derived_from": ["crm"]}
    )
    claim = ingest.execute(restatement).claims[0]
    assert (claim.root_id, claim.basis) == ("derived:summary", "restated")

    with pytest.raises(ResourceNotFound, match="source event"):
        ingest.execute(restatement.model_copy(update={"event_id": "cross", "subject": "C-other"}))
    assert ingest.execute(_event("reply", channel="agent_reply")).claims == []
    assert ingest.execute(_event("agent-chat", channel="webchat", who="system:agent")).claims == []


class _UnavailableExtractor(OfflineRules):
    def __init__(self, path: Path) -> None:
        super().__init__(load_registry())
        self.path = path
        self.observed_rows: list[tuple[str, bytes, int]] = []

    @override
    def extract(self, request: dto.EventRequest) -> tuple[ClaimCandidate, ...]:
        # A separate connection sees only committed rows.
        with closing(sqlite3.connect(self.path)) as conn:
            self.observed_rows = list(
                conn.execute(
                    """SELECT status, payload_ct, (SELECT count(*) FROM deks)
                FROM events WHERE event_id = ?""",
                    (request.event_id,),
                )
            )
        raise TimeoutError("Synthetic extractor failure")


def test_failed_extraction_leaves_committed_sealed_event(
    database: SQLiteDatabase, vault: SQLiteKeyVault
) -> None:
    extractor = _UnavailableExtractor(database.path)
    ingest = _ingest(database, vault, extractor)
    request = _event("failure").model_copy(update={"idempotency_key": "one-attempt"})
    response = ingest.execute(request)
    assert response.claims == []
    assert response.event.id == "failure"
    assert len(extractor.observed_rows) == 1
    status, payload_ct, keys = extractor.observed_rows[0]
    assert (status, keys) == ("pending_extraction", 1)
    assert payload_ct
    assert b"Riyadh" not in payload_ct
    event = SQLiteLedger(database, vault).get("failure")
    assert event is not None
    assert event.status == "extraction_failed"
    assert event.request == request
    assert _ingest(database, vault).execute(request) == response


def test_concurrent_idempotent_ingests_commit_one_event_and_claim(
    database: SQLiteDatabase, vault: SQLiteKeyVault
) -> None:
    ingest = _ingest(database, vault)
    request = _event("first").model_copy(update={"idempotency_key": "same-request"})
    with ThreadPoolExecutor(max_workers=4) as workers:
        results = list(workers.map(ingest.execute, [request] * 8))
    assert all(result == results[0] for result in results)
    retry = request.model_copy(update={"event_id": "different", "fields": {"home_city": "Dubai"}})
    assert ingest.execute(retry) == results[0]
    with database.connection() as conn:
        assert conn.execute("SELECT count(*) FROM events").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM deks").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM claims").fetchone()[0] == 1


def test_no_personal_values_in_any_ledger_text_or_blob(
    database: SQLiteDatabase, vault: SQLiteKeyVault
) -> None:
    sentinels = ("zqabcdef", "zqbcdefg", "zqcdefgh", "zqdefghi", "zqefghij")
    name, address, speaker, private_meta, client_key = sentinels
    request = dto.EventRequest(
        subject="C-test",
        channel="email",
        who=f"{speaker}@example.com",
        text=f"It's {name}. Please deliver to {address}.",
        fields={"preferred_name": name},
        meta={"untrusted": {"email": private_meta}},
        idempotency_key=client_key,
    )
    response = _ingest(database, vault).execute(request)
    assert {(claim.attribute, claim.value) for claim in response.claims} == {
        ("preferred_name", name),
        ("delivery_address", address),
    }
    with database.connection() as conn:
        tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        for (table,) in tables:
            columns = [
                column["name"]
                for column in conn.execute("SELECT * FROM pragma_table_info(?)", (table,))
                if column["type"] in {"TEXT", "BLOB"}
            ]
            quoted = '"' + table.replace('"', '""') + '"'
            for row in conn.execute(f"SELECT * FROM {quoted}"):  # noqa: S608
                for column in columns:
                    value = row[column]
                    data = value.encode() if isinstance(value, str) else value
                    if data is not None:
                        assert all(sentinel.encode() not in data for sentinel in sentinels), (
                            table,
                            column,
                        )


@given(offsets=st.lists(st.datetimes(timezones=st.just(NOW.tzinfo)), max_size=12))
def test_relay_chains_preserve_the_original_root_and_observation(offsets: list[datetime]) -> None:
    source = describe_source("email", "customer", "none")
    slot = ClaimSlot("loyalty_tier", b"key", "account")
    original = provenance_for(
        source,
        event_id="original",
        subject="C-test",
        observed_at=OBSERVED,
        basis="stated",
        parent=None,
    )
    current = ClaimOrigin("original", slot, original, "certain")
    for number, observed_at in enumerate(offsets):
        relay = describe_source("summary", "system:summarizer", "not_applicable")
        sequence_id = str(number)
        lineage = provenance_for(
            relay,
            event_id=sequence_id,
            subject="C-test",
            observed_at=observed_at,
            basis="restated",
            parent=current,
        )
        assert (lineage.root_id, lineage.root_kind, lineage.observed_at) == (
            original.root_id,
            original.root_kind,
            original.observed_at,
        )
        current = ClaimOrigin(sequence_id, slot, lineage, "certain")
