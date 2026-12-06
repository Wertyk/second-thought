"""Cache the result of a one-shot embedding request to loopback Ollama."""

from dataclasses import dataclass
from threading import Thread
from typing import Literal

import httpx
from pydantic import BaseModel, FiniteFloat, ValidationError

from second_thought.infrastructure.embeddings.local_url import embedding_url


class _EmbedResponse(BaseModel):
    embeddings: tuple[list[FiniteFloat]]


@dataclass(frozen=True, slots=True)
class EmbeddingHealth:
    status: Literal["pending", "ok", "unavailable", "wrong_dimension"]
    dimension: int | None = None


class OllamaEmbeddingProbe:
    def __init__(
        self,
        host: str,
        model: str,
        *,
        expected_dimension: int = 768,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._url = embedding_url(host, model).copy_with(path="/api/embed")
        self._model = model
        self._expected_dimension = expected_dimension
        self._transport = transport
        self._health = EmbeddingHealth("pending")

    @property
    def health(self) -> EmbeddingHealth:
        return self._health

    def start(self) -> None:
        Thread(target=self._check, name="ollama-embedding-probe", daemon=True).start()

    def _check(self) -> None:
        health = EmbeddingHealth("unavailable")
        try:
            with httpx.Client(timeout=15.0, trust_env=False, transport=self._transport) as client:
                response = client.post(
                    self._url, json={"model": self._model, "input": "Second Thought health probe"}
                )
                response.raise_for_status()
                (embedding,) = _EmbedResponse.model_validate_json(
                    response.content, strict=True
                ).embeddings
                dimension = len(embedding)
                status = "ok" if dimension == self._expected_dimension else "wrong_dimension"
                health = EmbeddingHealth(status, dimension=dimension)
        except httpx.HTTPError, ValidationError:
            pass
        self._health = health
