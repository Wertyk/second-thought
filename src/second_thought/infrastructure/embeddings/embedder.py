"""Loopback Ollama embeddings, with an atomic batch identity and a hashing fallback."""

import logging
import re
from collections.abc import Sequence
from hashlib import sha256
from typing import override
from unicodedata import normalize

import httpx
from pydantic import BaseModel, FiniteFloat, ValidationError

from second_thought.application.ports.models import Embedder, EmbeddingBatch, EmbedPrefix
from second_thought.infrastructure.embeddings.cache import EmbeddingCache, cache_key
from second_thought.infrastructure.embeddings.local_url import embedding_url
from second_thought.infrastructure.embeddings.vectors import unit_vector

_HASH_DIM = 384
_TERMS = re.compile(r"\w+")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_DEFAULT_MODEL = "nomic-embed-text:v1.5"
_DEFAULT_CACHE_MODEL_ID = "ollama:nomic-embed-text@0a109f422b47"
_LOG = logging.getLogger(__name__)
_HASH_BITS = 8


class _EmbeddingAPI(Embedder):
    @override
    async def embed_documents(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]:
        batch = await self.embed_batch(texts, prefix="search_document")
        return batch.vectors

    @override
    async def embed_query(self, text: str) -> tuple[float, ...]:
        batch = await self.embed_batch([text], prefix="search_query")
        return batch.vectors[0]


class HashingEmbedder(_EmbeddingAPI):
    @property
    @override
    def model_id(self) -> str:
        return "hash:v1:384"

    @property
    @override
    def dim(self) -> int:
        return _HASH_DIM

    @override
    async def embed_batch(self, texts: Sequence[str], *, prefix: EmbedPrefix) -> EmbeddingBatch:
        return EmbeddingBatch(self.model_id, self.dim, tuple(_hash(text) for text in texts), True)


def _hash(text: str) -> tuple[float, ...]:
    vector = [0.0] * _HASH_DIM
    terms = _TERMS.findall(normalize("NFKC", text).casefold())
    for term in terms:
        digest = sha256(term.encode()).digest()
        bucket = 1 + int.from_bytes(digest[:_HASH_BITS], "little") % (_HASH_DIM - 1)
        vector[bucket] += -1 if digest[_HASH_BITS] & 1 else 1
    # Reserve one bucket for empty input or exact sign cancellation.
    if not any(vector):
        vector[0] = 1
    return unit_vector(vector, _HASH_DIM)


class _Tag(BaseModel):
    name: str
    digest: str


class _Tags(BaseModel):
    models: list[_Tag]


class _Vectors(BaseModel):
    embeddings: list[list[FiniteFloat]]


class OllamaEmbedder(_EmbeddingAPI):
    def __init__(  # noqa: PLR0913
        self,
        host: str,
        model: str = _DEFAULT_MODEL,
        *,
        expected_dim: int = 768,
        cache: EmbeddingCache | None = None,
        cache_model_id: str | None = None,
        cache_only: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
        record_cache: bool = False,
        strict: bool = False,
    ) -> None:
        self._url = embedding_url(host, model)
        self._model = model
        name = model.rsplit("/", 1)[-1].split(":", maxsplit=1)[0]
        self._model_prefix = f"ollama:{name}@"
        if cache_only and cache_model_id is None and model == _DEFAULT_MODEL:
            cache_model_id = _DEFAULT_CACHE_MODEL_ID
        if cache_model_id is not None and not re.fullmatch(
            re.escape(self._model_prefix) + r"[0-9a-f]{12}", cache_model_id
        ):
            raise ValueError("Invalid Ollama embedding cache model ID")
        self._expected_dim = expected_dim
        self._cache = cache
        self._cache_model_id = cache_model_id
        self._cache_only = cache_only
        self._transport = transport
        self._record_cache = record_cache
        self._strict = strict
        self._hashing = HashingEmbedder()
        self._identity = (
            (cache_model_id, expected_dim)
            if cache_model_id is not None
            else (self._hashing.model_id, self._hashing.dim)
        )

    @property
    @override
    def model_id(self) -> str:
        return self._identity[0]

    @property
    @override
    def dim(self) -> int:
        return self._identity[1]

    @override
    async def embed_batch(self, texts: Sequence[str], *, prefix: EmbedPrefix) -> EmbeddingBatch:
        if self._cache_only:
            batch = self._cached_batch(self._cache_model_id, prefix, texts)
        else:
            batch = await self._live_batch(texts, prefix)
        if batch is None:
            if self._strict:
                raise ValueError(f"Local embedding unavailable for {prefix} (cache or daemon)")
            batch = await self._hashing.embed_batch(texts, prefix=prefix)
        self._identity = batch.model_id, batch.dim
        return batch

    def _cached_batch(
        self, model_id: str | None, prefix: EmbedPrefix, texts: Sequence[str]
    ) -> EmbeddingBatch | None:
        if model_id is None or self._cache is None:
            return None
        vectors = []
        for text in texts:
            vector = self._cache.get(model_id, prefix, text, self._expected_dim)
            if vector is None:
                if self._cache_only:
                    _LOG.warning(
                        "Embedding cache miss for %s (%s)",
                        prefix,
                        cache_key(model_id, prefix, text),
                    )
                return None
            vectors.append(vector)
        return EmbeddingBatch(model_id, self._expected_dim, tuple(vectors))

    async def _live_batch(self, texts: Sequence[str], prefix: EmbedPrefix) -> EmbeddingBatch | None:
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(15.0, connect=2.0),
                trust_env=False,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                digest = await self._digest(client)
                model_id = f"{self._model_prefix}{digest[:12]}"
                if (batch := self._cached_batch(model_id, prefix, texts)) is not None:
                    return batch
                if not texts:
                    return EmbeddingBatch(model_id, self._expected_dim, ())
                response = await client.post(
                    self._url.copy_with(path="/api/embed"),
                    json={
                        "model": self._model,
                        "input": [f"{prefix}: {text}" for text in texts],
                        "truncate": True,
                        "keep_alive": -1,
                    },
                )
                response.raise_for_status()
                raw = _Vectors.model_validate_json(response.content, strict=True).embeddings
                if len(raw) != len(texts) or await self._digest(client) != digest:
                    return None
                vectors = tuple(unit_vector(vector, self._expected_dim) for vector in raw)
                if self._record_cache and self._cache is not None:
                    for text, vector in zip(texts, raw, strict=True):
                        self._cache.put(model_id, prefix, text, vector)
                    return self._cached_batch(model_id, prefix, texts)
                return EmbeddingBatch(model_id, self._expected_dim, vectors)
        except httpx.HTTPError, ValidationError, ValueError:
            return None

    async def _digest(self, client: httpx.AsyncClient) -> str:
        response = await client.get(self._url.copy_with(path="/api/tags"))
        response.raise_for_status()
        tags = _Tags.model_validate_json(response.content)
        model = self._model if ":" in self._model.rsplit("/", 1)[-1] else f"{self._model}:latest"
        for tag in tags.models:
            digest = tag.digest.removeprefix("sha256:").lower()
            if tag.name == model and _DIGEST.fullmatch(digest):
                return digest
        raise ValueError("Ollama embedding model not installed")
