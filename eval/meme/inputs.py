"""Pinned MEME inputs, stratification, and the question schema."""

import random
from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, TypeAdapter

VENDOR = Path("eval/_vendor")
UPSTREAM = VENDOR / "MEME-public"
COMMIT = "c34f44be3a99078e9fb2afeb355abd6325083333"
DATA_REVISION = "7d02962893e7274cd76405b537516ecb824dfc9f"
DATA_PATH = VENDOR / "meme_nofiller.json"
DATA_SHA256 = "6f70485c6c8368f28ce7125aa5d5adca21cc170838b66d023578f99c84cb1bce"
AUDIT_PATH = UPSTREAM / "results/judge_audit_144.json"
SEED = 7
TASKS = ("Cas", "Abs", "Del", "ER")
type Task = Literal["Cas", "Abs", "Del", "ER", "Tr", "Agg"]


class Fact(BaseModel):
    entity: str
    value: str
    conveyed: bool
    conveyed_in_turn: int
    dependency_source: str | None = None
    is_if_then: bool = False
    type: str | None = None
    when_parent_is: str | None = None


class Turn(BaseModel):
    role: str
    content: str


class TranscriptSession(BaseModel):
    session_id: str
    timestamp: str
    conversation: list[Turn]


class Session(TranscriptSession):
    gold_facts: list[Fact] = []

    def transcript(self) -> TranscriptSession:
        return TranscriptSession(
            session_id=self.session_id, timestamp=self.timestamp, conversation=self.conversation
        )


class Question(BaseModel):
    task_type: Task
    entity_values: dict[str, str | list[str]]
    question: str

    @property
    def entity(self) -> str:
        return next(iter(self.entity_values))

    @property
    def value(self) -> str:
        value = self.entity_values[self.entity]
        return ", ".join(value) if isinstance(value, list) else value


class Phase(BaseModel):
    position_after_session: int
    questions: list[Question]


class Episode(BaseModel):
    episode_id: str
    sessions: list[Session]
    before_questions: Phase
    after_questions: Phase


def load_episodes() -> list[Episode]:
    data = DATA_PATH.read_bytes()
    if sha256(data).hexdigest() != DATA_SHA256:
        raise ValueError("MEME nofiller checksum mismatch. Run make fetch-bench.")
    return TypeAdapter(list[Episode]).validate_json(data)


def sample(episodes: Sequence[Episode]) -> list[Episode]:
    rng = random.Random(SEED)  # noqa: S311
    return [
        episode
        for domain in ("pl", "sw")
        for episode in rng.sample(
            sorted(
                (e for e in episodes if e.episode_id.startswith(f"{domain}_")),
                key=lambda e: e.episode_id,
            ),
            15,
        )
    ]
