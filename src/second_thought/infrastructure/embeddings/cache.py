"""Versioned embedding fixtures without source text."""

import json
from contextlib import suppress
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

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

    def put(self, model_id: str, prefix: EmbedPrefix, text: str, vector: list[float]) -> None:
        key = cache_key(model_id, prefix, text)
        destination = self._dir / f"{key}.json"
        self._dir.mkdir(parents=True, exist_ok=True)
        if destination.is_file():
            return
        entry = _CacheEntry(dim=len(vector), vector=vector)
        with TemporaryDirectory(dir=self._dir) as directory:
            temporary = Path(directory) / "vector.json"
            temporary.write_text(entry.model_dump_json() + "\n", encoding="utf-8")
            # Concurrent recordings of the same input must use the same published vector.
            with suppress(FileExistsError):
                destination.hardlink_to(temporary)
