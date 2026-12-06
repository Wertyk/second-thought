"""Versioned, read-only embedding fixtures without source text."""

import json
from hashlib import sha256
from pathlib import Path

from pydantic import BaseModel, ConfigDict, FiniteFloat, PositiveInt, ValidationError

from second_thought.application.ports.models import EmbedPrefix
from second_thought.infrastructure.embeddings.vectors import unit_vector


class _CacheEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    dim: PositiveInt
    vector: list[FiniteFloat]


def cache_key(model_id: str, prefix: EmbedPrefix, text: str) -> str:
    parts = [model_id, prefix, sha256(text.encode()).hexdigest()]
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


class EmbeddingCache:
    def __init__(self, directory: Path) -> None:
        self._dir = directory

    def get(
        self, model_id: str, prefix: EmbedPrefix, text: str, dim: int
    ) -> tuple[float, ...] | None:
        key = cache_key(model_id, prefix, text)
        try:
            entry = _CacheEntry.model_validate_json((self._dir / f"{key}.json").read_bytes())
            if entry.dim != dim:
                return None
            return unit_vector(entry.vector, dim)
        except OSError, ValidationError, ValueError:
            return None
