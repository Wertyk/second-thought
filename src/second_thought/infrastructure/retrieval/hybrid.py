"""Purpose-scoped claim retrieval with reciprocal rank fusion."""

import json
import re
from collections import defaultdict
from collections.abc import Callable, Sequence
from sqlite3 import Connection, Row
from typing import override

import numpy as np

from second_thought.application.ports.models import Embedder, EmbeddingBatch, EmbedPrefix
from second_thought.application.ports.storage import (
    Clock,
    HybridSearchIndex,
    HybridSearchResult,
    SearchHit,
    SearchRequest,
)
from second_thought.domain.model.registry import Registry
from second_thought.domain.services.scopes import scope_matches
from second_thought.infrastructure.embeddings.embedder import HashingEmbedder, _hash
from second_thought.infrastructure.embeddings.vectors import unit_vector
from second_thought.infrastructure.sqlite.beliefs import SQLiteBeliefs
from second_thought.infrastructure.sqlite.capabilities import load_sqlite_vec
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, to_millis
from second_thought.infrastructure.sqlite.ledger import purpose_consent_allows
from second_thought.infrastructure.sqlite.privacy_policy import (
    FingerprintVault,
    read_tombstones,
    restricted_attributes,
    value_hmac,
)

_TERMS = re.compile(r"[^\W_]+")
_LIMIT = 8
_RRF_K = 60

# Keep historical claims indexed so clock changes only affect eligibility.
_LIVE_CLAIMS = """
SELECT c.*, e.capture_purposes, e.observed_at AS event_observed_at,
    e.recorded_at AS event_recorded_at FROM claims c
JOIN events e ON c.event_id = e.event_id AND c.subject_id = e.subject_id
JOIN deks ck ON c.dek_id = ck.dek_id
WHERE c.status = 'active' AND (e.status = 'extracted' OR EXISTS (
    SELECT 1 FROM redacted_evidence r WHERE r.claim_id = c.claim_id
))
AND NOT EXISTS (
    SELECT 1 FROM beliefs b WHERE b.subject_id = c.subject_id AND b.attribute = c.attribute
    AND b.scope_kind = c.scope_kind AND b.scope_ref IS c.scope_ref
    AND (b.value_key = c.value_key OR b.value_key IS NULL)
    AND b.state = 'REVOKED'
)
"""


class SQLiteHybridSearch(HybridSearchIndex):
    def __init__(  # noqa: PLR0913
        self,
        database: SQLiteDatabase,
        registry: Registry,
        vault: FingerprintVault,
        embedder: Embedder,
        clock: Clock,
        *,
        enable_vec: bool = True,
        live_restrictions: bool = False,
    ) -> None:
        self._db = database
        self._registry = registry
        self._vault = vault
        self._embedder = embedder
        self._clock = clock
        self._enable_vec = enable_vec
        self._live_restrictions = live_restrictions
        self._hashing = HashingEmbedder()

    @override
    async def refresh(self) -> None:
        identity = await self._embedder.embed_batch([], prefix="search_document")
        await self._refresh_and_rank(identity)

    @override
    async def search(self, request: SearchRequest) -> HybridSearchResult:
        query = await self._embedder.embed_batch([request.query], prefix="search_query")
        return await self._refresh_and_rank(query, request)

    def search_current(
        self,
        request: SearchRequest,
        attributes: tuple[str, ...],
        *,
        embed: Callable[[Sequence[str], EmbedPrefix], EmbeddingBatch] | None = None,
    ) -> HybridSearchResult:
        """Rank the committed projection without refreshing or persisting an embedding."""
        hashing = self._hashing
        query = EmbeddingBatch(hashing.model_id, hashing.dim, (_hash(request.query),), True)
        with self._db.snapshot() as conn:
            now = to_millis(self._clock.now())
            rows = {
                row["claim_id"]: row
                for row in self._live_rows(conn)
                if row["attribute"] in attributes
                and row["observed_at"] <= now
                and row["recorded_at"] <= now
                and (row["valid_from"] is None or row["valid_from"] <= now)
                and (row["valid_to"] is None or row["valid_to"] > now)
            }
            ids = self._eligible(conn, request, list(rows.values()))
            eligible = json.dumps(ids)
            keyword = _fts_rank(conn, request.query, eligible)
            if embed is not None and ids:
                texts = [self._claim_text(rows[key]) for key in ids]
                asked = embed([request.query], "search_query")
                if not asked.degraded:
                    documents = embed(texts, "search_document")
                    if _identity(documents) == _identity(asked):
                        query = asked
                        scores = np.asarray(documents.vectors) @ np.asarray(query.vectors[0])
                        vectors = [
                            key
                            for key, _ in sorted(
                                zip(ids, scores, strict=True), key=lambda row: (-row[1], row[0])
                            )
                        ]
                        return self._current_hits(conn, rows, vectors, query, keyword)
            if self._is_hash_index(conn, query):
                vectors = _numpy_rank(conn, query, eligible)
            else:
                # The async index may contain local Ollama vectors. Keep turn
                # searches deterministic without replacing that index.
                vector = np.array(query.vectors[0])
                vectors = sorted(
                    ids,
                    key=lambda key: (-float(vector @ _hash(self._claim_text(rows[key]))), key),
                )
            return self._current_hits(conn, rows, vectors, query, keyword)

    @staticmethod
    def _current_hits(
        conn: Connection,
        rows: dict[str, Row],
        vectors: Sequence[str],
        query: EmbeddingBatch,
        keyword: Sequence[str],
    ) -> HybridSearchResult:
        hits = tuple(
            SearchHit(
                id=key,
                score=score,
                metadata={"belief_id": SQLiteBeliefs.identity_for_claim(rows[key])},
            )
            for key, score in _fuse_ranks(keyword, vectors)
        )
        return HybridSearchResult(hits, query.model_id, query.degraded)

    @staticmethod
    def _is_hash_index(conn: Connection, query: EmbeddingBatch) -> bool:
        row = conn.execute("SELECT value FROM meta WHERE key = 'claim_embedding_model'").fetchone()
        return row is not None and str(row[0]) == _identity_json(query)

    async def _refresh_and_rank(
        self, query: EmbeddingBatch, request: SearchRequest | None = None
    ) -> HybridSearchResult:
        while True:
            with self._db.transaction(), self._db.connection() as conn:
                rows = self._live_rows(conn)
                ids = {row["claim_id"] for row in rows}
                indexed = _indexed(conn, query)
                missing = [row for row in rows if indexed is None or row["claim_id"] not in indexed]
                if not missing and indexed is not None:
                    self._remove(conn, indexed - ids)
                    return self._rank(conn, query, request, rows)
                texts = [self._claim_text(row) for row in missing]

            embedder = self._hashing if query.model_id == self._hashing.model_id else self._embedder
            docs = await embedder.embed_batch(texts, prefix="search_document")
            if _identity(docs) != _identity(query):
                query_texts = [request.query] if request is not None else []
                query = await self._hashing.embed_batch(query_texts, prefix="search_query")
                continue

            with self._db.transaction(), self._db.connection() as conn:
                current = self._live_rows(conn)
                if [(row["claim_id"], row["dek_id"]) for row in current] != [
                    (row["claim_id"], row["dek_id"]) for row in rows
                ] or _indexed(conn, docs) != indexed:
                    continue
                new_ids = [row["claim_id"] for row in missing]
                if indexed is None:
                    self._replace(conn, docs, new_ids, texts)
                else:
                    self._remove(conn, (indexed - ids).union(new_ids))
                    self._insert(conn, docs, new_ids, texts)
                return self._rank(conn, query, request, current)

    def refresh_local(self, event_id: str | None = None, *, rebuild: bool = False) -> bool:
        """Index new rows in the write transaction, or rebuild during erasure hygiene."""
        with self._db.transaction(), self._db.connection() as conn:
            hashing = self._hashing
            identity = EmbeddingBatch(hashing.model_id, hashing.dim, (), True)
            active = _marker(conn, "claim_embedding_model")
            if not rebuild and active not in (None, _identity_json(identity)):
                # The async refresh can append documents using the active embedder.
                return False
            if rebuild:
                conn.execute("INSERT INTO fts_claims(fts_claims) VALUES ('optimize')")
                conn.execute("DROP TABLE fts_claims")
                conn.execute(
                    "CREATE VIRTUAL TABLE fts_claims USING fts5("
                    "body, content='', contentless_delete=1)"
                )
                conn.execute("INSERT INTO fts_claims(fts_claims, rank) VALUES ('secure-delete', 1)")
            replace_all = rebuild or active != _identity_json(identity)
            selected_event = None if replace_all else event_id
            rows = self._live_rows(conn, selected_event)
            indexed = None if replace_all else _indexed(conn, identity, selected_event)
            missing = [row for row in rows if indexed is None or row["claim_id"] not in indexed]
            texts = [self._claim_text(row) for row in missing]
            batch = EmbeddingBatch(
                hashing.model_id, hashing.dim, tuple(_hash(text) for text in texts), True
            )
            new_ids = [row["claim_id"] for row in missing]
            if indexed is None:
                self._replace(conn, batch, new_ids, texts)
            else:
                self._remove(conn, (indexed - {row["claim_id"] for row in rows}).union(new_ids))
                self._insert(conn, batch, new_ids, texts)
            if self._enable_vec and load_sqlite_vec(conn):
                _ensure_vec(conn, identity)
                return True
            return False

    def _live_rows(self, conn: Connection, event_id: str | None = None) -> list[Row]:
        if event_id is None:
            rows = conn.execute(_LIVE_CLAIMS + " ORDER BY c.claim_id")
            subjects = conn.execute("SELECT DISTINCT subject_id FROM tombstones")
        else:
            rows = conn.execute(
                _LIVE_CLAIMS + " AND c.event_id = ? ORDER BY c.claim_id", (event_id,)
            )
            subjects = conn.execute(
                """SELECT DISTINCT subject_id FROM tombstones
                WHERE subject_id = (SELECT subject_id FROM events WHERE event_id = ?)""",
                (event_id,),
            )
        tombstones = {
            subject: read_tombstones(conn, self._vault, subject) for (subject,) in subjects
        }
        return [
            row
            for row in rows
            if (spec := self._registry.attributes.get(row["attribute"])) is not None
            and (
                (marks := tombstones.get(row["subject_id"])) is None
                or marks.matching(
                    row["attribute"], spec.category, value_hmac(self._vault, row["value_key"])
                )
                is None
            )
        ]

    def _claim_text(self, row: Row) -> str:
        fields = {"value_ct": row["value_ct"]}
        if row["quote_ct"] is not None:
            fields["quote_ct"] = row["quote_ct"]
        plain = self._vault.open(
            row["subject_id"], row["dek_id"], fields, table="claims", record_id=row["claim_id"]
        )
        value = json.loads(plain["value_ct"])
        if not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False, sort_keys=True)
        quote = plain.get("quote_ct", b"").decode()
        return " ".join(
            filter(None, (self._registry.attributes[row["attribute"]].label, value, quote))
        )

    def _replace(
        self, conn: Connection, batch: EmbeddingBatch, ids: list[str], texts: list[str]
    ) -> None:
        conn.execute("DELETE FROM meta WHERE key = 'vec_claims_model'")
        conn.execute("DELETE FROM fts_claims")
        conn.execute("DELETE FROM search_claims")
        conn.execute("DELETE FROM embeddings WHERE item_kind = 'claim'")
        self._insert(conn, batch, ids, texts)
        conn.execute(
            """INSERT INTO meta VALUES ('claim_embedding_model', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
            (_identity_json(batch),),
        )

    def _vec_current(self, conn: Connection) -> bool:
        if _marker(conn, "vec_claims_model") is None:
            return False
        if self._enable_vec and load_sqlite_vec(conn):
            return True
        conn.execute("DELETE FROM meta WHERE key = 'vec_claims_model'")
        return False

    def _insert(
        self, conn: Connection, batch: EmbeddingBatch, ids: list[str], texts: list[str]
    ) -> None:
        use_vec = bool(ids) and self._vec_current(conn)
        for claim_id, text, vector in zip(ids, texts, batch.vectors, strict=True):
            row_id = conn.execute(
                """INSERT INTO search_claims (claim_id, model_id) VALUES (?, ?)
                RETURNING search_id""",
                (claim_id, batch.model_id),
            ).fetchone()[0]
            blob = _pack(vector, batch.dim)
            conn.execute("INSERT INTO fts_claims(rowid, body) VALUES (?, ?)", (row_id, text))
            conn.execute(
                "INSERT INTO embeddings VALUES ('claim', ?, ?, ?, ?)",
                (claim_id, batch.model_id, batch.dim, blob),
            )
            if use_vec:
                conn.execute(
                    "INSERT INTO vec_claims(rowid, embedding) VALUES (?, ?)", (row_id, blob)
                )

    def _remove(self, conn: Connection, ids: set[str]) -> None:
        if not ids:
            return
        rows = conn.execute(
            """SELECT search_id, claim_id FROM search_claims
            WHERE claim_id IN (SELECT value FROM json_each(?))""",
            (json.dumps(sorted(ids)),),
        ).fetchall()
        self._delete_rows(conn, rows)

    def _delete_rows(self, conn: Connection, rows: list[Row]) -> None:
        use_vec = bool(rows) and self._vec_current(conn)
        for row_id, claim_id in rows:
            if use_vec:
                conn.execute("DELETE FROM vec_claims WHERE rowid = ?", (row_id,))
            conn.execute("DELETE FROM fts_claims WHERE rowid = ?", (row_id,))
            conn.execute("DELETE FROM search_claims WHERE search_id = ?", (row_id,))
            conn.execute(
                "DELETE FROM embeddings WHERE item_kind = 'claim' AND item_id = ?", (claim_id,)
            )

    @override
    def delete(self, subject: str, ids: Sequence[str]) -> None:
        """Remove derived rows. Refresh indexes any claim still live in the ledger."""
        with self._db.transaction(), self._db.connection() as conn:
            rows = conn.execute(
                """SELECT search_id, c.claim_id FROM search_claims JOIN claims c USING (claim_id)
                WHERE c.subject_id = ? AND c.claim_id IN (SELECT value FROM json_each(?))""",
                (subject, json.dumps(list(ids))),
            ).fetchall()
            self._delete_rows(conn, rows)

    def drop_vec(self) -> None:
        with self._db.connection() as conn:
            if conn.execute("SELECT 1 FROM sqlite_schema WHERE name = 'vec_claims'").fetchone():
                if not load_sqlite_vec(conn):
                    raise RuntimeError("Cannot erase an existing vec0 index without sqlite-vec")
                conn.execute("DROP TABLE vec_claims")
            conn.execute("DELETE FROM meta WHERE key = 'vec_claims_model'")

    def _rank(
        self,
        conn: Connection,
        query: EmbeddingBatch,
        request: SearchRequest | None,
        rows: list[Row],
    ) -> HybridSearchResult:
        use_vec = self._enable_vec and load_sqlite_vec(conn)
        if use_vec:
            _ensure_vec(conn, query)
        if request is None:
            return HybridSearchResult((), query.model_id, query.degraded)
        ids = self._eligible(conn, request, rows)
        if not ids:
            return HybridSearchResult((), query.model_id, query.degraded)
        eligible = json.dumps(ids)
        vectors = (
            _vec_rank(conn, query, eligible) if use_vec else _numpy_rank(conn, query, eligible)
        )
        keyword = _fts_rank(conn, request.query, eligible)
        hits = tuple(
            SearchHit(id=claim_id, score=score, metadata={})
            for claim_id, score in _fuse_ranks(keyword, vectors)
        )
        return HybridSearchResult(hits, query.model_id, query.degraded)

    def _eligible(self, conn: Connection, request: SearchRequest, rows: list[Row]) -> list[str]:
        when = self._clock.now()
        if not purpose_consent_allows(
            conn,
            self._registry,
            self._vault,
            request.subject,
            request.purpose,
            valid_at=when,
            tx_at=when,
        ):
            return []
        now = to_millis(when)
        restrictions = restricted_attributes(
            conn,
            self._registry,
            request.subject,
            request.purpose,
            lifted_after=None if self._live_restrictions else now,
        )
        superseded = {
            (row["attribute"], row["scope_kind"], row["scope_ref"], row["value_key"])
            for row in conn.execute(
                """SELECT attribute, scope_kind, scope_ref, value_key FROM beliefs
                WHERE subject_id = ? AND state = 'SUPERSEDED'
                AND valid_to <= ? AND recorded_at <= ?""",
                (request.subject, now, now),
            )
        }
        retired = {
            row[0]
            for row in conn.execute(
                """SELECT r.claim_id FROM claim_retirements r JOIN claims c USING (claim_id)
                WHERE c.subject_id = ? AND r.valid_to <= ?""",
                (request.subject, now),
            )
        }
        return [
            row["claim_id"]
            for row in rows
            if row["subject_id"] == request.subject
            and max(
                row["observed_at"],
                row["recorded_at"],
                row["activated_at"] or row["recorded_at"],
                row["event_observed_at"],
                row["event_recorded_at"],
            )
            <= now
            and (row["valid_to"] is None or now < row["valid_to"])
            and row["claim_id"] not in retired
            and (row["attribute"], row["scope_kind"], row["scope_ref"], row["value_key"])
            not in superseded
            and _in_scope(row, request)
            and request.purpose in json.loads(row["capture_purposes"])
            and request.purpose in self._registry.attributes[row["attribute"]].allowed_purposes
            and row["attribute"] not in restrictions
        ]


def _marker(conn: Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return str(row[0]) if row is not None else None


def _indexed(
    conn: Connection, batch: EmbeddingBatch, event_id: str | None = None
) -> set[str] | None:
    if _marker(conn, "claim_embedding_model") != _identity_json(batch):
        return None
    sql = """SELECT s.claim_id FROM search_claims s JOIN claims c USING (claim_id)
        JOIN embeddings e ON e.item_kind = 'claim' AND e.item_id = s.claim_id
            AND e.model_id = s.model_id
        WHERE s.model_id = ? AND e.dim = ?"""
    params = (batch.model_id, batch.dim)
    rows = (
        conn.execute(sql, params)
        if event_id is None
        else conn.execute(sql + " AND c.event_id = ?", (*params, event_id))
    )
    return {row[0] for row in rows}


def _identity(batch: EmbeddingBatch) -> tuple[str, int]:
    return batch.model_id, batch.dim


def _fuse_ranks(*rankings: Sequence[str]) -> list[tuple[str, float]]:
    scores: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, claim_id in enumerate(ranking, 1):
            scores[claim_id] += 1 / (_RRF_K + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:_LIMIT]


def _identity_json(batch: EmbeddingBatch) -> str:
    return json.dumps(_identity(batch))


def _in_scope(row: Row, request: SearchRequest) -> bool:
    scopes = {
        "account": request.account_ref,
        "household": request.household_ref,
        "order": request.order_ref,
        "policy": request.policy_ref,
    }
    kind = row["scope_kind"]
    return scope_matches(
        kind, row["scope_ref"], subject=request.subject, requested_ref=scopes.get(kind)
    )


def _pack(vector: Sequence[float], dim: int) -> bytes:
    return np.asarray(unit_vector(vector, dim), dtype="<f4").tobytes()


def _ensure_vec(conn: Connection, batch: EmbeddingBatch) -> None:
    marker = conn.execute("SELECT value FROM meta WHERE key = 'vec_claims_model'").fetchone()
    identity = _identity_json(batch)
    if marker is not None and marker[0] == identity:
        return
    conn.execute("DROP TABLE IF EXISTS vec_claims")
    conn.execute(
        "CREATE VIRTUAL TABLE vec_claims USING vec0("
        f"embedding float[{batch.dim}] distance_metric=cosine)"
    )
    conn.execute(
        """INSERT INTO vec_claims(rowid, embedding)
        SELECT s.search_id, e.vec FROM search_claims s JOIN embeddings e
        ON e.item_kind = 'claim' AND e.item_id = s.claim_id AND e.model_id = s.model_id
        WHERE e.model_id = ? AND e.dim = ? ORDER BY s.search_id""",
        (batch.model_id, batch.dim),
    )
    conn.execute(
        "INSERT INTO meta VALUES ('vec_claims_model', ?) ON CONFLICT(key) DO UPDATE "
        "SET value = excluded.value",
        (identity,),
    )


def _vec_rank(conn: Connection, query: EmbeddingBatch, eligible: str) -> list[str]:
    # Exact cosine over eligible rows gives a deterministic claim-ID tie break.
    rows = conn.execute(
        """SELECT s.claim_id FROM vec_claims v JOIN search_claims s ON v.rowid = s.search_id
        WHERE s.claim_id IN (SELECT value FROM json_each(?)) AND s.model_id = ?
        ORDER BY vec_distance_cosine(v.embedding, ?), s.claim_id""",
        (eligible, query.model_id, _pack(query.vectors[0], query.dim)),
    )
    return [row[0] for row in rows]


def _numpy_rank(conn: Connection, query: EmbeddingBatch, eligible: str) -> list[str]:
    rows = conn.execute(
        """SELECT item_id, vec FROM embeddings WHERE item_kind = 'claim'
        AND model_id = ? AND dim = ? AND item_id IN (SELECT value FROM json_each(?))""",
        (query.model_id, query.dim, eligible),
    ).fetchall()
    if not rows:
        return []
    matrix = np.stack([np.frombuffer(row["vec"], dtype="<f4") for row in rows]).astype(np.float64)
    vector = np.array(unit_vector(query.vectors[0], query.dim))
    scores = (matrix @ vector) / np.linalg.norm(matrix, axis=1)
    ordered = sorted(
        zip(scores, (row["item_id"] for row in rows), strict=True),
        key=lambda result: (-result[0], result[1]),
    )
    return [claim_id for _, claim_id in ordered]


def _fts_rank(conn: Connection, text: str, eligible: str) -> list[str]:
    terms = list(dict.fromkeys(_TERMS.findall(text)))[:64]
    if not terms:
        return []
    rows = conn.execute(
        """SELECT s.claim_id FROM fts_claims JOIN search_claims s ON fts_claims.rowid = s.search_id
        WHERE fts_claims MATCH ? AND s.claim_id IN (SELECT value FROM json_each(?))
        ORDER BY bm25(fts_claims), s.claim_id""",
        (" OR ".join(f'"{term}"' for term in terms), eligible),
    )
    return [row[0] for row in rows]
