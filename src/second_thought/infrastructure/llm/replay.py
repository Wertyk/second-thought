"""Canonical replay keys and file-backed responses."""

import json
from hashlib import sha256
from pathlib import Path

from pydantic import JsonValue, ValidationError

from second_thought.infrastructure.llm.prompts.models import Input


class ReplayEntry(Input):
    response: str


def canonical_json(value: JsonValue) -> str:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


def replay_key(model: str, prompt: str, inputs: dict[str, JsonValue]) -> str:
    return sha256(
        canonical_json({"model": model, "prompt": prompt, "input": inputs}).encode()
    ).hexdigest()


class ReplayFixtures:
    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def get(self, key: str) -> ReplayEntry | None:
        try:
            return ReplayEntry.model_validate_json((self._directory / f"{key}.json").read_bytes())
        except FileNotFoundError:
            return None
        except OSError, ValidationError:
            raise ValueError(f"Invalid replay fixture {key}") from None
