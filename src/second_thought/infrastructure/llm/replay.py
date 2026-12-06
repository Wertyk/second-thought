"""Canonical replay keys and file-backed responses."""

import json
from asyncio import Lock
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import JsonValue, TypeAdapter, ValidationError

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

    def put(self, key: str, response: str) -> None:
        if not _valid_key(key):
            raise ValueError("Invalid replay fixture key")
        self._directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self._directory, delete=False) as handle:
            temporary = Path(handle.name)
        try:
            temporary.write_text(ReplayEntry(response=response).model_dump_json(), encoding="utf-8")
            temporary.replace(self._directory / f"{key}.json")
        finally:
            temporary.unlink(missing_ok=True)


class ReplayRecorder:
    """Capture final daemon responses from the isolated scenario run."""

    def __init__(self, fixtures: ReplayFixtures | None = None) -> None:
        self._entries: dict[str, str] = {}
        self._missing: set[str] = set()
        self.locks: dict[str, Lock] = {}
        self._fixtures = fixtures
        self.calls = 0
        self.cost = Decimal(0)
        self.input_tokens = 0
        self.output_tokens = 0

    def count_call(self, cost: Decimal, input_tokens: int, output_tokens: int) -> None:
        self.calls += 1
        self.cost += cost
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens

    def response(self, key: str) -> str | None:
        return self._entries.get(key)

    def lock_for(self, key: str) -> Lock:
        return self.locks.setdefault(key, Lock())

    def capture(self, key: str, response: str | None) -> None:
        if response is None and key not in self._entries:
            self._missing.add(key)
        elif response is not None:
            self._missing.discard(key)
            self._entries.setdefault(key, response)
            if self._fixtures is not None:
                self._fixtures.put(key, response)

    def save(self, path: Path) -> int:
        if self._missing or not self._entries:
            raise ValueError(f"Daemon responses missing for {len(self._missing)} scenario inputs")
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(self._entries, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        temporary.replace(path)
        return len(self._entries)


def export_recording(
    source: Path,
    destination: Path,
    *,
    manifest: Path | None = None,
    retain: frozenset[str] = frozenset(),
    merge: bool = False,
) -> int:
    entries = TypeAdapter(dict[str, str]).validate_json(source.read_bytes())
    if not entries or not all(_valid_key(key) for key in entries):
        raise ValueError("Invalid scenario recording keys")
    previous = (
        read_replay_keys(manifest) if manifest is not None and manifest.exists() else frozenset()
    )
    destination.mkdir(parents=True, exist_ok=True)
    for key, response in sorted(entries.items()):
        target = destination / f"{key}.json"
        temporary = target.with_suffix(".tmp")
        temporary.write_text(
            ReplayEntry(response=response).model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        temporary.replace(target)
    if manifest is not None:
        keys = previous | entries.keys() if merge else entries.keys()
        for key in sorted(previous - keys - retain):
            (destination / f"{key}.json").unlink(missing_ok=True)
        temporary = manifest.with_suffix(".tmp")
        temporary.write_text(json.dumps(sorted(keys), indent=2) + "\n", encoding="utf-8")
        temporary.replace(manifest)
    return len(entries)


def read_replay_keys(manifest: Path) -> frozenset[str]:
    keys = TypeAdapter(list[str]).validate_json(manifest.read_bytes())
    if keys != sorted(set(keys)) or not all(_valid_key(key) for key in keys):
        raise ValueError(f"{manifest.name} must list sorted, unique replay keys")
    return frozenset(keys)


def _valid_key(key: str) -> bool:
    return len(key) == sha256().digest_size * 2 and not set(key) - set("0123456789abcdef")
