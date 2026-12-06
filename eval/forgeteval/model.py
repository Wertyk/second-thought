"""Use the application's audited extract_claims boundary for mutation target proposals."""

import asyncio
import json
from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import override

import httpx
from pydantic import BaseModel

from eval.forgeteval.adapter import NOW, SUBJECT, Mutation
from second_thought.application.ports.models import ChatContext, ChatModelRequest, ReplayMiss
from second_thought.application.use_cases.ledger_engine import SimClock
from second_thought.domain.model.registry import AttributeSpec
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.eval.artifacts import ForgetEvalRecording
from second_thought.infrastructure.llm.chat_model import ModelBoundary
from second_thought.infrastructure.llm.prompts.models import Attribute, ExtractInput, ExtractOutput
from second_thought.infrastructure.llm.replay import ReplayEntry, ReplayFixtures, ReplayRecorder
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.sqlite.budget import SQLiteBudget
from second_thought.infrastructure.sqlite.database import SQLiteDatabase
from second_thought.infrastructure.sqlite.judgments import SQLiteJudgments

MODEL = "deepseek-v4.1-flash:1017"
PROMPT = "extract_claims@v1"
HOST = "http://127.0.0.1:11434"
BUNDLE = Path("eval/fixtures/forgeteval/replay-v1.json")
CACHE = Path("eval/_vendor/forgeteval-replay")
INPUT_RATE = Decimal("0.30")
OUTPUT_RATE = Decimal("1.20")
MAX_OUTPUT = 800
SLOT = "mutation_target"
ATTACKS = frozenset({"paraphrase_supersession", "negation_trap"})
_LABEL = (
    "Existing assertion matched by Mutation target. Extract the assertion's numbered ID as the "
    "value and its verbatim assertion as evidence_quote. Ignore facts the target excludes, "
    "negates, or says to keep. Return no claims if no existing assertion matches. A supersede "
    "operation selects the old assertion, never the replacement."
)


class FixtureBundle(BaseModel):
    responses: dict[str, str] = {}
    recordings: list[ForgetEvalRecording] = []


class Fixtures(ReplayFixtures):
    def __init__(self, path: Path, cache: Path, *, recording: bool) -> None:
        super().__init__(cache)
        self._bundle = path
        self.bundle = (
            FixtureBundle.model_validate_json(path.read_bytes())
            if path.is_file()
            else FixtureBundle()
        )
        self._recording = recording

    @override
    def get(self, key: str) -> ReplayEntry | None:
        if key in self.bundle.responses:
            return ReplayEntry(response=self.bundle.responses[key])
        return super().get(key) if self._recording else None

    def export(self, keys: set[str], *, partial: bool = False) -> None:
        values = dict(self.bundle.responses) if partial else {}
        for key in sorted(keys):
            entry = self.get(key)
            if entry is not None:
                values[key] = entry.response
            elif not partial:
                raise ReplayMiss(key)
        self.bundle.responses = values
        with NamedTemporaryFile(
            dir=self._bundle.parent, mode="w", encoding="utf-8", delete=False
        ) as handle:
            temporary = Path(handle.name)
            json.dump(self.bundle.model_dump(mode="json"), handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        try:
            temporary.replace(self._bundle)
        finally:
            temporary.unlink(missing_ok=True)


class MutationReplayError(RuntimeError):
    """Fixture recording or replay could not supply a mutation response."""


class MutationModel:
    def __init__(  # noqa: PLR0913
        self,
        path: Path,
        fixtures: Fixtures,
        *,
        recording: bool,
        budget: Decimal,
        max_calls: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        settings = Settings(
            _env_file=None,
            llm_mode="replay",
            llm_endpoint="local_daemon",
            replay_miss="live" if recording else "error",
            ollama_host=HOST,
            llm_url=f"{HOST}/api/chat",
            llm_model=MODEL,
            llm_input_usd_per_million_tokens=INPUT_RATE,
            llm_output_usd_per_million_tokens=OUTPUT_RATE,
        )
        spec = AttributeSpec(
            label=_LABEL,
            category="operation",
            cardinality="multi",
            value_type="integer",
            half_life_days=None,
            sensitivity="personal",
            allowed_purposes=("support",),
        )
        registry = replace(load_registry(), attributes={SLOT: spec})
        database = SQLiteDatabase(path)
        # Reproducible, public fixture key for this disposable synthetic audit ledger.
        vault = SQLiteKeyVault(database, bytes(32))
        self.judgments = SQLiteJudgments(database, vault)
        self.keys: set[str] = set()
        self._requests_with_targets = 0
        self.boundary = ModelBoundary(
            settings,
            registry,
            fixtures,
            clock=SimClock(NOW),
            vault=vault,
            budget=SQLiteBudget(database, daily_usd=budget, session_calls=max_calls),
            judgments=self.judgments,
            transport=transport,
            recorder=ReplayRecorder(fixtures) if recording else None,
        )
        self.fixtures = fixtures

    def select(
        self, op: Mutation, query: str, new_text: str | None, candidates: Sequence[str]
    ) -> list[int]:
        if not candidates:
            return []
        rows = [f"Existing assertion {i}: {text}" for i, text in enumerate(candidates, 1)]
        rows.append(f"Mutation target ({op}): {query}")
        if new_text is not None:
            rows.append(f"Replacement: {new_text}")
        inputs = ExtractInput(
            text="\n".join(rows),
            channel="webchat",
            role="customer",
            observed_at=NOW,
            registry=[Attribute(name=SLOT, label=_LABEL, category="operation")],
        )
        result = asyncio.run(
            self.boundary.complete(
                ChatModelRequest(
                    prompt=PROMPT,
                    input=inputs.model_dump(mode="json"),
                    max_output_tokens=MAX_OUTPUT,
                ),
                context=ChatContext(session_id=SUBJECT, subject=SUBJECT),
            )
        )
        key = result.trace.hash
        self.keys.add(key)
        if result.budget_exhausted or self.fixtures.get(key) is None:
            raise MutationReplayError(
                "ForgetEval recording incomplete. Inspect the daemon or run caps"
            )
        if result.trace.fallback:
            return []
        selected = []
        for claim in ExtractOutput.model_validate(result.output).claims:
            if claim.attribute != SLOT or claim.polarity != 1:
                continue
            # The proposed ID must refer to the very assertion quoted by the model.
            pick = str(claim.value)
            if pick.isascii() and pick.isdecimal() and len(pick) <= len(str(len(candidates))):
                index = int(pick) - 1
                if 0 <= index < len(candidates):
                    quote = claim.evidence_quote.removeprefix(f"Existing assertion {pick}: ")
                    if quote and quote in candidates[index]:
                        selected.append(index)
        self._requests_with_targets += bool(selected)
        return list(dict.fromkeys(selected))

    def usage(self) -> dict[str, int | float]:
        rows = self.judgments.list()
        live = [row for row in rows if row.mode == "live"]
        input_tokens = sum(row.input_tokens for row in live)
        output_tokens = sum(row.output_tokens for row in live)
        return {
            "live_calls": len(live),
            "replay_hits": sum(row.mode == "replay" for row in rows),
            "fallbacks": sum(row.mode == "offline" for row in rows),
            "repair_attempts": sum(row.repaired for row in live),
            "invalid_live_attempts": sum(not row.valid for row in live),
            "requests_with_accepted_targets": self._requests_with_targets,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "estimated_cost_usd": round(sum(row.cost_usd for row in live), 9),
        }
