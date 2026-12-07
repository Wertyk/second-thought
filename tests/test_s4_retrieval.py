import asyncio
import json
import math
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from os import getenv
from pathlib import Path
from secrets import token_bytes

import httpx
import pytest
from hypothesis import given
from hypothesis import strategies as st

from second_thought.application import dto
from second_thought.application.ports.models import ChatContext, ChatModelRequest
from second_thought.application.ports.storage import SearchRequest
from second_thought.application.use_cases.ingest_event import IngestEvent
from second_thought.application.use_cases.ledger_engine import SimClock
from second_thought.bootstrap import build_model_adapters
from second_thought.domain.model.registry import Registry
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.embeddings.cache import EmbeddingCache, cache_key
from second_thought.infrastructure.embeddings.embedder import HashingEmbedder, OllamaEmbedder
from second_thought.infrastructure.llm.offline_rules import OfflineRules
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.retrieval.hybrid import SQLiteHybridSearch
from second_thought.infrastructure.sqlite.capabilities import check_sqlite
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, to_millis
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger

_HOST = "http://127.0.0.1:11434"
_MODEL = "nomic-embed-text:v1.5"
_NOW = datetime.fromisoformat("2026-12-06T09:00:00+03:00")
_SUBJECT = "synthetic-subject"
_QUERY = "What is my name?"
_DOC = "Preferred name Mira My name is Mira"
_CACHE_MODEL = "ollama:nomic-embed-text@0a109f422b47"
_CACHE_PATH = Path("data/fixtures/embed_cache")


def _forbid_network(_: httpx.Request) -> httpx.Response:
    pytest.fail("The embedding adapter tried to use the network")


def _tags(digit: str = "a") -> httpx.Response:
    return httpx.Response(200, json={"models": [{"name": _MODEL, "digest": digit * 64}]})


@pytest.mark.parametrize(
    ("host", "model"),
    [
        ("http://192.0.2.1:11434", _MODEL),
        ("http://localhost.example:11434", _MODEL),
        ("http://127.0.0.1:11434/?proxy=1", _MODEL),
        (_HOST, "nomic-embed-text:cloud"),
        (_HOST, "nomic-embed-text:v1.5-cloud"),
    ],
)
def test_embedder_refuses_remote_hosts_and_cloud_models(host: str, model: str) -> None:
    with pytest.raises(ValueError, match=r"requires? a (loopback|local)"):
        OllamaEmbedder(host, model, transport=httpx.MockTransport(_forbid_network))


def test_embedder_uses_local_tags_prefixes_dimension_and_normalization() -> None:
    sent: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        assert "Authorization" not in request.headers
        if request.url.path == "/api/tags":
            return _tags()
        assert request.method == "POST"
        assert request.url.path == "/api/embed"
        payload = json.loads(request.content)
        sent.append(payload)
        return httpx.Response(200, json={"embeddings": [[3.0, 4.0, 0.0]] * len(payload["input"])})

    embedder = OllamaEmbedder(
        "http://localhost:11434", expected_dim=3, transport=httpx.MockTransport(respond)
    )
    docs = asyncio.run(embedder.embed_batch(["first", "second"], prefix="search_document"))
    assert docs.model_id == "ollama:nomic-embed-text@aaaaaaaaaaaa"
    assert docs.dim == 3
    assert not docs.degraded
    assert docs.vectors == ((0.6, 0.8, 0.0),) * 2
    assert asyncio.run(embedder.embed_query("first")) == (0.6, 0.8, 0.0)
    assert [payload["input"] for payload in sent] == [
        ["search_document: first", "search_document: second"],
        ["search_query: first"],
    ]
    assert {payload["model"] for payload in sent} == {_MODEL}


@pytest.mark.parametrize("bad_vector", [[1.0, 2.0], [0.0, 0.0, 0.0], ["1", 2, 3]])
def test_embedder_degrades_the_entire_batch_on_invalid_vectors(bad_vector: list[object]) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return _tags()
        return httpx.Response(200, json={"embeddings": [[1.0, 2.0, 3.0], bad_vector]})

    embedder = OllamaEmbedder(_HOST, expected_dim=3, transport=httpx.MockTransport(respond))
    batch = asyncio.run(embedder.embed_batch(["one", "two"], prefix="search_document"))
    assert batch == asyncio.run(
        HashingEmbedder().embed_batch(["one", "two"], prefix="search_document")
    )
    assert batch.degraded
    assert (batch.model_id, batch.dim) == ("hash:v1:384", 384)


@given(st.text(max_size=100))
def test_hash_vectors_are_unit_and_deterministic_for_any_text(text: str) -> None:
    embedder = HashingEmbedder()
    document = asyncio.run(embedder.embed_documents([text]))[0]
    query = asyncio.run(embedder.embed_query(text))
    assert query == document
    assert len(query) == 384
    assert math.hypot(*query) == pytest.approx(1)


def test_embedding_cache_is_keyed_by_model_prefix_and_text_and_needs_no_daemon(
    caplog: pytest.LogCaptureFixture,
) -> None:
    cache = EmbeddingCache(_CACHE_PATH)
    embedder = OllamaEmbedder(
        _HOST, cache=cache, cache_only=True, transport=httpx.MockTransport(_forbid_network)
    )
    query = asyncio.run(embedder.embed_batch([_QUERY], prefix="search_query"))
    document = asyncio.run(embedder.embed_batch([_DOC], prefix="search_document"))
    assert not caplog.messages, "\n".join(caplog.messages)
    assert query.model_id == document.model_id == _CACHE_MODEL
    assert not query.degraded
    assert not document.degraded
    assert math.hypot(*query.vectors[0]) == pytest.approx(1)
    assert cache.get(_CACHE_MODEL, "search_document", _QUERY, 768) is None
    assert cache.get("ollama:nomic-embed-text@aaaaaaaaaaaa", "search_query", _QUERY, 768) is None
    assert cache.get(_CACHE_MODEL, "search_query", _QUERY.lower(), 768) is None
    assert (_CACHE_PATH / f"{cache_key(_CACHE_MODEL, 'search_document', _DOC)}.json").is_file()
    absent = "Other query"
    missing = asyncio.run(embedder.embed_batch([_QUERY, absent], prefix="search_query"))
    assert missing.model_id == "hash:v1:384"
    assert missing.degraded
    key = cache_key(_CACHE_MODEL, "search_query", absent)
    assert f"Embedding cache miss for search_query ({key})" in caplog.messages


@pytest.mark.skipif(
    getenv("RUN_LIVE_OLLAMA") != "1", reason="Set RUN_LIVE_OLLAMA=1 to test local Ollama"
)
def test_live_mac_ollama_embedding() -> None:
    try:
        with httpx.Client(timeout=1, trust_env=False) as client:
            response = client.get(f"{_HOST}/api/tags")
            response.raise_for_status()
            if not any(model["name"] == _MODEL for model in response.json()["models"]):
                pytest.skip("Local Ollama does not have the default embedding model")
    except httpx.HTTPError:
        pytest.skip("Local Mac Ollama is unavailable")
    embedder = OllamaEmbedder(_HOST)
    batch = asyncio.run(embedder.embed_batch(["Synthetic local embedding"], prefix="search_query"))
    assert not batch.degraded
    assert batch.model_id.startswith("ollama:nomic-embed-text@")
    assert batch.dim == 768
    assert math.hypot(*batch.vectors[0]) == pytest.approx(1)


@dataclass
class _Ledger:
    db: SQLiteDatabase
    vault: SQLiteKeyVault
    registry: Registry
    clock: SimClock
    ingest: IngestEvent
    store: SQLiteLedger

    def add(
        self,
        event_id: str,
        *,
        subject: str = _SUBJECT,
        fields: dict[str, dto.JsonValue] | None = None,
        purposes: tuple[dto.Purpose, ...] = (dto.Purpose.SUPPORT,),
        text: str | None = None,
    ) -> str:
        result = self.ingest.execute(
            dto.EventRequest(
                event_id=event_id,
                channel="chat",
                subject=subject,
                fields=fields or {},
                text=text,
                purposes=list(purposes),
                observed_at=self.clock.now(),
            )
        )
        (claim,) = result.claims
        return claim.id


@pytest.fixture
def ledger(tmp_path: Path) -> _Ledger:
    db = SQLiteDatabase(tmp_path / "session.db")
    vault = SQLiteKeyVault(db, token_bytes(32))
    store = SQLiteLedger(db, vault)
    clock = SimClock(_NOW)
    registry = load_registry()
    ingest = IngestEvent(store, db, vault, OfflineRules(registry), clock=clock, registry=registry)
    return _Ledger(db, vault, registry, clock, ingest, store)


def test_keyless_replay_and_cached_retrieval_using_composed_adapters(
    ledger: _Ledger,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        llm_mode="replay",
        llm_endpoint="direct",
        replay_miss="error",
    )
    adapters = build_model_adapters(
        settings, ledger.db, ledger.registry, ledger.vault, ledger.clock
    )
    claim_id = ledger.add("mira-event", text="My name is Mira.")
    request = ChatModelRequest(
        prompt="extract_claims@v1",
        input={
            "text": "My name is Mira.",
            "role": "customer",
            "channel": "chat",
            "observed_at": _NOW.isoformat(),
        },
    )
    context = ChatContext("replay", _SUBJECT, ("mira-event",))
    chat = asyncio.run(adapters.chat.complete(request, context=context))
    assert chat.trace.mode == "replay"
    retrieval = asyncio.run(
        adapters.search.search(SearchRequest(_SUBJECT, dto.Purpose.SUPPORT, _QUERY))
    )
    assert retrieval.model_id == _CACHE_MODEL
    assert not retrieval.degraded
    assert [hit.id for hit in retrieval.hits] == [claim_id]
    assert retrieval.hits[0].score == pytest.approx(2 / 61)


@pytest.mark.parametrize("enable_vec", [False, True])
def test_hybrid_filters_live_subject_scope_and_purpose_before_rrf(
    ledger: _Ledger,
    enable_vec: bool,
) -> None:
    if enable_vec and not check_sqlite().sqlite_vec_loaded:
        pytest.skip("This sqlite build has no sqlite-vec extension")
    support = dto.Purpose.SUPPORT
    marketing = dto.Purpose.MARKETING
    fulfilment = dto.Purpose.FULFILMENT
    general = (support, marketing)
    name = ledger.add("valid", fields={"preferred_name": "Mira"}, purposes=general)
    capture_only = ledger.add("capture", fields={"preferred_name": "Mira"}, purposes=(marketing,))
    restricted = ledger.add("restricted", fields={"health_condition": "Mira"}, purposes=general)
    ledger.add(
        "other-subject", subject="other", fields={"preferred_name": "Mira"}, purposes=general
    )
    pending = ledger.add("pending", fields={"preferred_name": "Mira"}, purposes=general)
    revoked = ledger.add("revoked", fields={"preferred_language": "en"}, purposes=general)
    shredded = ledger.add("shredded", fields={"preferred_name": "Mira"}, purposes=general)
    member = ledger.add("member", fields={"authorized_pickup": "Mira"}, purposes=(fulfilment,))

    ledger.store.clear_payload("shredded", receipt_id="receipt-shredded", shredded_at=_NOW)
    with ledger.db.connection() as conn:
        conn.execute("UPDATE claims SET status = 'pending_consent' WHERE claim_id = ?", (pending,))
        conn.execute("UPDATE claims SET scope_ref = 'member-1' WHERE claim_id = ?", (member,))
        conn.execute(
            """INSERT INTO tombstones(tombstone_id, subject_id, attribute, scope, blocks,
            consent_required_for, receipt_id) VALUES ('ts', ?, 'preferred_language',
            'attribute', '[]', '[]', 'receipt-forgotten')""",
            (_SUBJECT,),
        )
        conn.execute(
            "INSERT INTO restrictions VALUES ('restricted', ?, 'health', ?, ?, ?)",
            (_SUBJECT, support, to_millis(_NOW), to_millis(_NOW + timedelta(days=1))),
        )

    search = SQLiteHybridSearch(
        ledger.db,
        ledger.registry,
        ledger.vault,
        HashingEmbedder(),
        ledger.clock,
        enable_vec=enable_vec,
    )
    request = SearchRequest(_SUBJECT, support, '"Mira" OR "{literal}"')
    initial = asyncio.run(search.search(request))
    assert [hit.id for hit in initial.hits] == [name]
    assert initial.hits[0].score == pytest.approx(2 / 61)
    marketing_hits = asyncio.run(search.search(replace(request, purpose=marketing)))
    assert {hit.id for hit in marketing_hits.hits} == {name, capture_only}
    assert not asyncio.run(search.search(replace(request, purpose=fulfilment))).hits
    member_hits = asyncio.run(
        search.search(replace(request, purpose=fulfilment, household_ref="member-1"))
    )
    assert [hit.id for hit in member_hits.hits] == [member]
    ledger.clock.set(_NOW + timedelta(days=1))
    after_lift = asyncio.run(search.search(request))
    assert {hit.id for hit in after_lift.hits} == {name, restricted}
    with ledger.db.connection() as conn:
        indexed = {row[0] for row in conn.execute("SELECT item_id FROM embeddings")}
        assert indexed.isdisjoint([revoked, shredded, pending])
        assert conn.execute("SELECT body FROM fts_claims LIMIT 1").fetchone()[0] is None
        assert (
            conn.execute("SELECT v FROM fts_claims_config WHERE k = 'secure-delete'").fetchone()[0]
            == 1
        )
        assert (
            bool(conn.execute("SELECT 1 FROM sqlite_schema WHERE name = 'vec_claims'").fetchone())
            == enable_vec
        )


def test_retrieval_reembeds_all_claims_on_model_change_without_mixing(ledger: _Ledger) -> None:
    ledger.add("first", fields={"preferred_name": "Mira"})
    ledger.add("others", subject="other", fields={"preferred_name": "Sana"})
    digest = "a"
    degraded = False
    document_requests: list[tuple[str, int]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return _tags(digest)
        inputs = json.loads(request.content)["input"]
        if inputs[0].startswith("search_document:"):
            document_requests.append((digest, len(inputs)))
            if degraded:
                return httpx.Response(503)
        vector = [1, 0, 0] if digest == "a" else [0, 0, 1]
        return httpx.Response(200, json={"embeddings": [vector for _ in inputs]})

    embedder = OllamaEmbedder(_HOST, expected_dim=3, transport=httpx.MockTransport(respond))
    search = SQLiteHybridSearch(ledger.db, ledger.registry, ledger.vault, embedder, ledger.clock)
    request = SearchRequest(_SUBJECT, dto.Purpose.SUPPORT, "Mira")
    first = asyncio.run(search.search(request))
    assert first.model_id == "ollama:nomic-embed-text@aaaaaaaaaaaa"
    assert len(first.hits) == 1
    digest = "b"
    degraded = True
    second = asyncio.run(search.search(request))
    assert second.model_id == "hash:v1:384"
    assert second.degraded
    with ledger.db.connection() as conn:
        assert list(map(tuple, conn.execute("SELECT DISTINCT model_id, dim FROM embeddings"))) == [
            ("hash:v1:384", 384),
        ]
    degraded = False
    final = asyncio.run(search.search(request))
    assert final.model_id == "ollama:nomic-embed-text@bbbbbbbbbbbb"
    assert document_requests == [("a", 2), ("b", 2), ("b", 2)]
    with ledger.db.connection() as conn:
        assert list(map(tuple, conn.execute("SELECT DISTINCT model_id, dim FROM embeddings"))) == [
            (final.model_id, 3),
        ]
        if check_sqlite().sqlite_vec_loaded:
            assert conn.execute("SELECT value FROM meta WHERE key = 'vec_claims_model'").fetchone()[
                0
            ] == (json.dumps([final.model_id, 3]))


def test_hybrid_returns_at_most_eight_with_deterministic_ties(ledger: _Ledger) -> None:
    claim_ids = [
        ledger.add(f"synthetic-{index}", fields={"preferred_name": "Mira"}) for index in range(10)
    ]
    search = SQLiteHybridSearch(
        ledger.db,
        ledger.registry,
        ledger.vault,
        HashingEmbedder(),
        ledger.clock,
    )
    request = SearchRequest(_SUBJECT, dto.Purpose.SUPPORT, "Mira")
    first = asyncio.run(search.search(request))
    second = asyncio.run(search.search(request))
    assert [hit.id for hit in first.hits] == sorted(claim_ids)[:8]
    assert first == second
    assert [hit.score for hit in first.hits] == pytest.approx([2 / rank for rank in range(61, 69)])


def test_removing_live_evidence_evicts_fts_and_vector_rows(ledger: _Ledger) -> None:
    claim_id = ledger.add("evicted", fields={"preferred_name": "faunasearchsentinel"})
    search = SQLiteHybridSearch(
        ledger.db,
        ledger.registry,
        ledger.vault,
        HashingEmbedder(),
        ledger.clock,
    )
    request = SearchRequest(_SUBJECT, dto.Purpose.SUPPORT, "faunasearchsentinel")
    first = asyncio.run(search.search(request))
    assert [hit.id for hit in first.hits] == [claim_id]
    ledger.store.clear_payload("evicted", receipt_id="receipt-shredded", shredded_at=_NOW)
    assert not asyncio.run(search.search(request)).hits
    with ledger.db.connection() as conn:
        assert not conn.execute(
            "SELECT 1 FROM fts_claims WHERE fts_claims MATCH ?", (request.query,)
        ).fetchone()
        assert not conn.execute(
            "SELECT 1 FROM embeddings WHERE item_id = ?", (claim_id,)
        ).fetchone()
        assert not conn.execute("SELECT 1 FROM decisions").fetchone()
        assert not conn.execute("SELECT 1 FROM actions").fetchone()


def test_rrf_fuses_before_truncating_the_result(ledger: _Ledger) -> None:
    for index in range(8):
        ledger.add(f"keyword-{index}", fields={"preferred_name": f"target target target {index}"})
        ledger.add(f"semantic-{index}", fields={"preferred_name": f"semantic {index}"})
    combined = ledger.add("combined", fields={"preferred_name": "target combined"})

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return _tags()
        vectors = []
        for text in json.loads(request.content)["input"]:
            if text.startswith("search_query:") or "semantic" in text:
                vectors.append([1.0, 0.0])
            elif "combined" in text:
                vectors.append([0.8, 0.6])
            else:
                vectors.append([0.0, 1.0])
        return httpx.Response(200, json={"embeddings": vectors})

    embedder = OllamaEmbedder(_HOST, expected_dim=2, transport=httpx.MockTransport(respond))
    search = SQLiteHybridSearch(ledger.db, ledger.registry, ledger.vault, embedder, ledger.clock)
    result = asyncio.run(search.search(SearchRequest(_SUBJECT, dto.Purpose.SUPPORT, "target")))
    assert len(result.hits) == 8
    assert {hit.id: hit.score for hit in result.hits}[combined] == pytest.approx(2 / 69)


def test_search_rewinds_to_before_observation_and_recording(ledger: _Ledger) -> None:
    observed = _NOW - timedelta(days=2)
    result = ledger.ingest.execute(
        dto.EventRequest(
            event_id="recorded-later",
            channel="chat",
            subject=_SUBJECT,
            observed_at=observed,
            fields={"preferred_name": "Mira"},
        )
    )
    search = SQLiteHybridSearch(
        ledger.db, ledger.registry, ledger.vault, HashingEmbedder(), ledger.clock
    )
    request = SearchRequest(_SUBJECT, dto.Purpose.SUPPORT, "Mira")
    assert [hit.id for hit in asyncio.run(search.search(request)).hits] == [result.claims[0].id]
    for when in (observed - timedelta(days=1), observed, _NOW - timedelta(milliseconds=1)):
        ledger.clock.set(when)
        assert not asyncio.run(search.search(request)).hits
    ledger.clock.set(_NOW)
    future = _NOW + timedelta(days=1)
    later = ledger.ingest.execute(
        dto.EventRequest(
            event_id="observed-later",
            channel="chat",
            subject=_SUBJECT,
            observed_at=future,
            fields={"preferred_name": "Sana"},
        )
    )
    assert [hit.id for hit in asyncio.run(search.search(request)).hits] == [result.claims[0].id]
    ledger.clock.set(future)
    assert {hit.id for hit in asyncio.run(search.search(request)).hits} == {
        result.claims[0].id,
        later.claims[0].id,
    }


@pytest.mark.parametrize(
    ("attribute", "kind", "value", "purpose"),
    [
        ("authorized_pickup", "household", "Mira", dto.Purpose.FULFILMENT),
        ("loyalty_tier", "account", "gold", dto.Purpose.SUPPORT),
        ("return_window_days", "policy", 21, dto.Purpose.SUPPORT),
    ],
)
def test_ingested_scope_references_filter_search(
    ledger: _Ledger, attribute: str, kind: str, value: dto.JsonValue, purpose: dto.Purpose
) -> None:
    search = SQLiteHybridSearch(
        ledger.db, ledger.registry, ledger.vault, HashingEmbedder(), ledger.clock
    )
    claim_ids = {}
    for ref in ("first", "second"):
        result = ledger.ingest.execute(
            dto.EventRequest(
                event_id=f"{kind}-{ref}",
                channel="chat",
                subject=_SUBJECT,
                fields={attribute: value},
                meta={"scope": {"kind": kind, "ref": ref}},
                purposes=[purpose],
            )
        )
        claim_ids[ref] = result.claims[0].id

    for ref, claim_id in claim_ids.items():
        request = SearchRequest(_SUBJECT, purpose, str(value), **{f"{kind}_ref": ref})
        assert [hit.id for hit in asyncio.run(search.search(request)).hits] == [claim_id]
    assert not asyncio.run(search.search(SearchRequest(_SUBJECT, purpose, str(value)))).hits


def test_legacy_account_claim_cannot_match_an_explicit_account(ledger: _Ledger) -> None:
    claim = ledger.add("legacy-account", fields={"loyalty_tier": "gold"})
    search = SQLiteHybridSearch(
        ledger.db, ledger.registry, ledger.vault, HashingEmbedder(), ledger.clock
    )
    request = SearchRequest(_SUBJECT, dto.Purpose.SUPPORT, "gold")
    assert [hit.id for hit in asyncio.run(search.search(request)).hits] == [claim]
    assert not asyncio.run(search.search(replace(request, account_ref="different-account"))).hits


def test_retrieval_embeds_only_new_documents_when_model_is_unchanged(ledger: _Ledger) -> None:
    ledger.add("initial", fields={"preferred_name": "Mira"})
    document_counts = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return _tags()
        inputs = json.loads(request.content)["input"]
        if inputs[0].startswith("search_document:"):
            document_counts.append(len(inputs))
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0] for _ in inputs]})

    embedder = OllamaEmbedder(_HOST, expected_dim=2, transport=httpx.MockTransport(respond))
    search = SQLiteHybridSearch(ledger.db, ledger.registry, ledger.vault, embedder, ledger.clock)
    request = SearchRequest(_SUBJECT, dto.Purpose.SUPPORT, "Mira")
    first = asyncio.run(search.search(request))
    second_id = ledger.add("added", fields={"preferred_name": "Mira"})
    second = asyncio.run(search.search(request))
    assert {hit.id for hit in second.hits} == {first.hits[0].id, second_id}
    assert document_counts == [1, 1]
