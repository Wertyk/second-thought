"""Purpose-scoped claim retrieval with reciprocal rank fusion."""

import json
import re
from collections import defaultdict
from collections.abc import Sequence
from sqlite3 import Connection, Row
from typing import override

import numpy as np

from second_thought.application.ports.models import Embedder, EmbeddingBatch
from second_thought.application.ports.storage import (
    Clock,
    HybridSearchIndex,
    HybridSearchResult,
    SearchHit,
    SearchRequest,
)
from second_thought.domain.model.registry import Registry
from second_thought.infrastructure.embeddings.embedder import HashingEmbedder, _hash
from second_thought.infrastructure.embeddings.vectors import unit_vector
from second_thought.infrastructure.sqlite.beliefs import SQLiteBeliefs
from second_thought.infrastructure.sqlite.capabilities import load_sqlite_vec
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, to_millis
from second_thought.infrastructure.sqlite.privacy_policy import (
    FingerprintVault,
    read_tombstones,
    restricted_attributes,
    value_hmac,
)

_TERMS = re.compile(r"[^\W_]+")
_LIMIT = 8
_RRF_K = 60

_LIVE_CLAIMS = """
SELECT c.*, e.capture_purposes FROM claims c
JOIN events e ON c.event_id = e.event_id AND c.subject_id = e.subject_id
JOIN deks ck ON c.dek_id = ck.dek_id
WHERE c.status = 'active' AND (e.status = 'extracted' OR EXISTS (
    SELECT 1 FROM redacted_evidence r WHERE r.claim_id = c.claim_id
))
AND NOT EXISTS (
    SELECT 1 FROM beliefs b WHERE b.subject_id = c.subject_id AND b.attribute = c.attribute
    AND b.scope_kind = c.scope_kind AND b.scope_ref IS c.scope_ref
    AND (b.value_key = c.value_key OR (b.state = 'REVOKED' AND b.value_key IS NULL))
    AND b.state IN ('REVOKED', 'SUPERSEDED')
)
ORDER BY c.claim_id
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
        self, request: SearchRequest, attributes: tuple[str, ...]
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
            keyword = _fts_rank(conn, request.query, eligible)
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
                ids = [row["claim_id"] for row in rows]
                if self._is_current(conn, query, ids):
                    return self._rank(conn, query, request, rows)
                texts = [self._claim_text(row) for row in rows]

            embedder = self._hashing if query.model_id == self._hashing.model_id else self._embedder
            docs = await embedder.embed_batch(texts, prefix="search_document")
            if _identity(docs) != _identity(query):
                query_texts = [request.query] if request is not None else []
                query = await self._hashing.embed_batch(query_texts, prefix="search_query")
                docs = await self._hashing.embed_batch(texts, prefix="search_document")

            with self._db.transaction(), self._db.connection() as conn:
                current = self._live_rows(conn)
                if [row["claim_id"] for row in current] != ids:
                    continue
                if not self._is_current(conn, docs, ids):
                    self._replace(conn, docs, ids, texts)
                return self._rank(conn, query, request, current)

    def refresh_local(self, *, rebuild: bool = False) -> bool:
        """Rebuild offline projections within the caller's write transaction."""
        with self._db.transaction(), self._db.connection() as conn:
            rows = self._live_rows(conn)
            ids = [row["claim_id"] for row in rows]
            hashing = self._hashing
            identity = EmbeddingBatch(hashing.model_id, hashing.dim, (), True)
            if rebuild:
                conn.execute("INSERT INTO fts_claims(fts_claims) VALUES ('optimize')")
                conn.execute("DROP TABLE fts_claims")
                conn.execute(
                    "CREATE VIRTUAL TABLE fts_claims USING fts5("
                    "body, content='', contentless_delete=1)"
                )
                conn.execute("INSERT INTO fts_claims(fts_claims, rank) VALUES ('secure-delete', 1)")
            if rebuild or not self._is_current(conn, identity, ids):
                texts = [self._claim_text(row) for row in rows]
                batch = EmbeddingBatch(
                    hashing.model_id, hashing.dim, tuple(_hash(text) for text in texts), True
                )
                self._replace(conn, batch, ids, texts)
            if self._enable_vec and load_sqlite_vec(conn):
                _ensure_vec(conn, identity)
                return True
            return False

    def _live_rows(self, conn: Connection) -> list[Row]:
        tombstones = {
            subject: read_tombstones(conn, self._vault, subject)
            for (subject,) in conn.execute("SELECT DISTINCT subject_id FROM tombstones")
        }
        return [
            row
            for row in conn.execute(_LIVE_CLAIMS)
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

    @staticmethod
    def _is_current(conn: Connection, batch: EmbeddingBatch, ids: list[str]) -> bool:
        active = conn.execute(
            "SELECT value FROM meta WHERE key = 'claim_embedding_model'"
        ).fetchone()
        if active is None or active[0] != _identity_json(batch):
            return False
        return ids == [
            row[0]
            for row in conn.execute(
                """SELECT s.claim_id FROM search_claims s JOIN embeddings e
                ON e.item_kind = 'claim' AND e.item_id = s.claim_id AND e.model_id = s.model_id
                WHERE s.model_id = ? AND e.dim = ? ORDER BY s.claim_id""",
                (batch.model_id, batch.dim),
            )
        ]

    @staticmethod
    def _replace(conn: Connection, batch: EmbeddingBatch, ids: list[str], texts: list[str]) -> None:
        conn.execute("DELETE FROM meta WHERE key = 'vec_claims_model'")
        conn.execute("DELETE FROM fts_claims")
        conn.execute("DELETE FROM search_claims")
        conn.execute("DELETE FROM embeddings WHERE item_kind = 'claim'")
        for row_id, (claim_id, text, vector) in enumerate(
            zip(ids, texts, batch.vectors, strict=True), 1
        ):
            conn.execute(
                "INSERT INTO search_claims VALUES (?, ?, ?)", (row_id, claim_id, batch.model_id)
            )
            conn.execute("INSERT INTO fts_claims(rowid, body) VALUES (?, ?)", (row_id, text))
            conn.execute(
                "INSERT INTO embeddings VALUES ('claim', ?, ?, ?, ?)",
                (claim_id, batch.model_id, batch.dim, _pack(vector, batch.dim)),
            )
        conn.execute(
            """INSERT INTO meta VALUES ('claim_embedding_model', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
            (_identity_json(batch),),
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
            if rows:
                conn.execute("DELETE FROM meta WHERE key = 'vec_claims_model'")
                for row_id, claim_id in rows:
                    conn.execute("DELETE FROM fts_claims WHERE rowid = ?", (row_id,))
                    conn.execute("DELETE FROM search_claims WHERE search_id = ?", (row_id,))
                    conn.execute(
                        "DELETE FROM embeddings WHERE item_kind = 'claim' AND item_id = ?",
                        (claim_id,),
                    )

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
        restrictions = restricted_attributes(
            conn,
            self._registry,
            request.subject,
            request.purpose,
            lifted_after=None if self._live_restrictions else to_millis(self._clock.now()),
        )
        return [
            row["claim_id"]
            for row in rows
            if row["subject_id"] == request.subject
            and _in_scope(row, request)
            and request.purpose in json.loads(row["capture_purposes"])
            and request.purpose in self._registry.attributes[row["attribute"]].allowed_purposes
            and row["attribute"] not in restrictions
        ]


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
    kind, ref = row["scope_kind"], row["scope_ref"]
    if kind == "self":
        return ref is None or bool(ref == request.subject)
    if kind == "account":
        return ref is None or bool(ref == request.account_ref)
    scopes = {
        "household": request.household_ref,
        "order": request.order_ref,
        "policy": request.policy_ref,
    }
    return ref is not None and bool(ref == scopes.get(kind))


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
