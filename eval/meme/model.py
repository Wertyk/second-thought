"""Isolated MEME budget, replay cache, and usage from the boundary's judgment log."""

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

import httpx

from second_thought.application.ports.models import ChatContext, ChatModelResult, ReplayMiss
from second_thought.application.use_cases.ledger_engine import SimClock
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.llm.chat_model import ModelBoundary, TextPrompt
from second_thought.infrastructure.llm.replay import ReplayFixtures, ReplayRecorder
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.sqlite.budget import SQLiteBudget
from second_thought.infrastructure.sqlite.database import SQLiteDatabase
from second_thought.infrastructure.sqlite.judgments import SQLiteJudgments

MODEL = "deepseek-v4.1-flash:1017"
HOST = "http://127.0.0.1:11434"
CACHE = Path("eval/_vendor/meme-replay")
NOW = datetime(2026, 12, 6, 6, tzinfo=UTC)
_FAILURE_LIMIT = 3
type Mode = Literal["live", "replay", "offline"]


@dataclass(frozen=True)
class ModelReply:
    result: ChatModelResult | None
    unavailable: str | None


class ModelSession:
    def __init__(  # noqa: PLR0913
        self,
        path: Path,
        mode: Mode,
        budget: Decimal,
        max_calls: int,
        *,
        model: str = MODEL,
        transport: httpx.AsyncBaseTransport | None = None,
        replay_dir: Path | None = None,
        strict_replay: bool = False,
    ) -> None:
        settings = Settings(
            _env_file=None,
            llm_endpoint="local_daemon",
            ollama_host=HOST,
            llm_mode="replay" if mode == "live" else mode,
            replay_miss="live" if mode == "live" else "error",
            llm_model=model,
        )
        self.mode = mode
        self._strict_replay = strict_replay
        self.replay_misses: Counter[str] = Counter()
        self.missing_input_bytes = 0
        self.missing_output_token_caps = 0
        self._consecutive_failures = 0
        self._stop_reason: str | None = None
        database = SQLiteDatabase(path)
        # Public fixture key for synthetic audit data in an isolated local scratch DB.
        vault = SQLiteKeyVault(database, bytes(32))
        self.judgments = SQLiteJudgments(database, vault)
        fixtures = ReplayFixtures(replay_dir if replay_dir is not None else CACHE)
        self.boundary = ModelBoundary(
            settings,
            load_registry(),
            fixtures,
            clock=SimClock(NOW),
            vault=vault,
            budget=SQLiteBudget(database, daily_usd=budget, session_calls=max_calls),
            judgments=self.judgments,
            transport=transport,
            recorder=ReplayRecorder(fixtures) if mode == "live" else None,
        )

    async def complete(self, prompt: TextPrompt, text: str, subject: str) -> ModelReply:
        try:
            result = await self.boundary.complete_text(
                prompt,
                text,
                context=ChatContext(session_id="meme-run", subject=subject),
                allow_live=self._stop_reason is None,
            )
        except ReplayMiss:
            if self._strict_replay:
                raise
            if self.mode == "replay":
                self.replay_misses[prompt.id] += 1
                self.missing_input_bytes += len(text.encode())
                self.missing_output_token_caps += prompt.max_tokens
            return ModelReply(None, self._stop_reason or "replay fixture unavailable")
        if result.trace.mode == "offline":
            reason = (
                "budget or call cap reached" if result.budget_exhausted else "model unavailable"
            )
            if self.mode == "live":
                self._consecutive_failures += 1
                if self._consecutive_failures >= _FAILURE_LIMIT:
                    self._stop_reason = reason
            return ModelReply(None, reason)
        self._consecutive_failures = 0
        return ModelReply(result, None)

    def usage(self, prefix: str = "") -> dict[str, int | float]:
        rows = [r for r in self.judgments.list() if r.subject.startswith(prefix)]
        live = [r for r in rows if r.mode == "live"]
        input_tokens = sum(r.input_tokens for r in live)
        output_tokens = sum(r.output_tokens for r in live)
        return {
            "live_calls": len(live),
            "replay_hits": sum(r.mode == "replay" for r in rows),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "estimated_cost_usd": round(sum(r.cost_usd for r in live), 9),
        }
