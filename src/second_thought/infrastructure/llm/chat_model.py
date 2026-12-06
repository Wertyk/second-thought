"""Live, replay and offline chat behind the application model port."""

import asyncio
import json
import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal
from threading import BoundedSemaphore
from time import perf_counter
from typing import cast, override
from uuid import uuid4

import httpx

from second_thought.application import dto
from second_thought.application.ports.models import (
    BudgetGuard,
    ChatContext,
    ChatModel,
    ChatModelRequest,
    ChatModelResult,
    ReplayMiss,
)
from second_thought.application.ports.storage import Clock, JudgmentLog, JudgmentRecord
from second_thought.domain.model.registry import Registry
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.llm.jsonio import ModelOutputError, parse_output
from second_thought.infrastructure.llm.ollama_chat import (
    ChatResult,
    JsonObject,
    OllamaChat,
    OllamaChatError,
)
from second_thought.infrastructure.llm.postchecks import Postchecks
from second_thought.infrastructure.llm.prompts import PROMPTS, Prompt, models
from second_thought.infrastructure.llm.proposals import PromptInput, Proposals
from second_thought.infrastructure.llm.replay import (
    ReplayFixtures,
    ReplayRecorder,
    canonical_json,
    replay_key,
)
from second_thought.infrastructure.llm.usage import ModelUsage
from second_thought.infrastructure.sqlite.privacy_policy import FingerprintVault

_SLOTS = BoundedSemaphore(3)
_QUEUE_TIMEOUT = 20
_LOG = logging.getLogger(__name__)
_MILLION = 1_000_000
deferred_judgments = ContextVar[list[Callable[[], None]] | None]("deferred_judgments", default=None)


@asynccontextmanager
async def _live_slot() -> AsyncGenerator[bool]:
    # The limiter is shared even if callers run separate event loops in different threads.
    try:
        async with asyncio.timeout(_QUEUE_TIMEOUT):
            while not _SLOTS.acquire(blocking=False):
                await asyncio.sleep(0.02)
    except TimeoutError:
        yield False
        return
    try:
        yield True
    finally:
        _SLOTS.release()


@dataclass(frozen=True)
class _Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    cost: Decimal = Decimal(0)

    def __add__(self, other: _Usage) -> _Usage:
        return _Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.latency_ms + other.latency_ms,
            self.cost + other.cost,
        )


@dataclass(frozen=True)
class _Attempt:
    usage: _Usage = _Usage()
    output: models.Output | None = field(default=None, repr=False)
    validation_error: str | None = None
    retryable: bool = False
    budget_exhausted: bool = False
    response: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class _Call:
    prompt: Prompt | TextPrompt
    model: str
    context: ChatContext
    data: PromptInput | None = field(repr=False)
    messages: tuple[JsonObject, ...] = field(repr=False)
    digest: str
    cap: int


@dataclass(frozen=True)
class TextPrompt:
    """A trusted caller's versioned, already rendered user prompt with a JSON contract."""

    id: str
    output_model: type[models.Output]
    max_tokens: int
    fallback: models.Output


class ModelBoundary(ChatModel):
    def __init__(  # noqa: PLR0913
        self,
        settings: Settings,
        registry: Registry,
        fixtures: ReplayFixtures,
        *,
        clock: Clock,
        vault: FingerprintVault,
        budget: BudgetGuard,
        judgments: JudgmentLog,
        transport: httpx.AsyncBaseTransport | None = None,
        recorder: ReplayRecorder | None = None,
        usage: ModelUsage | None = None,
    ) -> None:
        self._settings = settings
        self._fixtures = fixtures
        self._clock = clock
        self._budget = budget
        self._judgments = judgments
        self._transport = transport
        self._recorder = recorder
        self._usage = usage
        self._proposals = Proposals(registry, Postchecks(registry, vault))

    @override
    async def complete(self, request: ChatModelRequest, *, context: ChatContext) -> ChatModelResult:
        prompt = PROMPTS[request.prompt]
        data = cast("PromptInput", prompt.input_model.model_validate(request.input))
        inputs = data.model_dump(mode="json")
        configured = (
            self._settings.llm_model_judge
            if isinstance(data, (models.JudgeInput, models.LeakJudgeInput))
            else None
        )
        model = (
            (request.model or configured or self._settings.llm_model)
            .removesuffix(":cloud")
            .removesuffix("-cloud")
        )
        call = _Call(
            prompt,
            model,
            context,
            data,
            (
                {"role": "system", "content": prompt.instructions},
                {"role": "user", "content": canonical_json(inputs)},
            ),
            replay_key(model, prompt.id, inputs),
            min(prompt.max_tokens, request.max_output_tokens or prompt.max_tokens),
        )
        return await self._complete(call)

    async def complete_text(
        self, prompt: TextPrompt, text: str, *, context: ChatContext, allow_live: bool = True
    ) -> ChatModelResult:
        model = self._settings.llm_model.removesuffix(":cloud").removesuffix("-cloud")
        # A separate key shape prevents collisions with registered JSON-input prompts.
        return await self._complete(
            _Call(
                prompt,
                model,
                context,
                None,
                ({"role": "user", "content": text},),
                replay_key(model, prompt.id, {"rendered_user_prompt": text}),
                prompt.max_tokens,
            ),
            allow_live=allow_live,
        )

    def _recording_cache(self, call: _Call) -> ChatModelResult | None:
        if self._recorder is None:
            return None
        response = self._recorder.response(call.digest)
        if response is None:
            response = self._fixture_response(call)
        if response is not None:
            if self._usage is not None:
                self._recorder.capture(call.digest, response)
                return self._replay(call, response)
            attempt = self._validate(call, response, _Usage())
            if attempt.output is not None:
                self._recorder.capture(call.digest, response)
                return _result(call, attempt.output, "replay", attempt.usage)
        return None

    def _fixture_response(self, call: _Call) -> str | None:
        try:
            entry = self._fixtures.get(call.digest)
        except ValueError:
            if self._usage is None:
                raise
            self._usage.misses += 1
            raise ReplayMiss(call.digest) from None
        return entry.response if entry is not None else None

    def _replay(self, call: _Call, response: str) -> ChatModelResult:
        if self._usage is not None:
            self._usage.replay_hits += 1
        attempt = self._validate(call, response, _Usage())
        self._audit(
            call,
            "replay",
            attempt.usage,
            response,
            valid=attempt.output is not None,
            fallback=attempt.output is None,
        )
        if attempt.output is not None:
            return _result(call, attempt.output, "replay", attempt.usage)
        _LOG.warning("Invalid replay response for %s (%s)", call.prompt.id, call.digest)
        return self._offline(call, fallback=True)

    async def _complete(self, call: _Call, *, allow_live: bool = True) -> ChatModelResult:
        if self._usage is not None:
            self._usage.requests[call.prompt.id] += 1
        match self._settings.llm_mode:
            case "replay":
                if (response := self._fixture_response(call)) is not None:
                    return self._replay(call, response)
                if self._usage is not None:
                    self._usage.misses += 1
                _LOG.warning("Replay fixture miss for %s (%s)", call.prompt.id, call.digest)
                match self._settings.replay_miss:
                    case "error":
                        raise ReplayMiss(call.digest)
                    case "live":
                        if not allow_live:
                            raise ReplayMiss(call.digest)
                        return await self._live(call)
                    case "offline":
                        return self._offline(call, fallback=True)
            case "live":
                if not allow_live:
                    raise ReplayMiss(call.digest)
                if self._usage is not None and self._recorder is not None:
                    async with self._recorder.lock_for(call.digest):
                        return await self._live(call)
                return await self._live(call)
            case "offline":
                return self._offline(call, fallback=False)

    async def _live(self, call: _Call) -> ChatModelResult:  # noqa: PLR0912
        if (cached := self._recording_cache(call)) is not None:
            return cached
        if self._usage is not None:
            self._usage.misses += 1
        try:
            client = OllamaChat(self._settings)
        except OllamaChatError:
            if self._usage is not None:
                raise ReplayMiss(call.digest) from None
            return self._offline(call, fallback=True)
        messages: list[JsonObject] = list(call.messages)
        usage = _Usage()
        response = None
        repaired = retried = False
        while True:
            attempt = await self._dispatch(client, call, messages, repaired=repaired)
            usage += attempt.usage
            if attempt.response is not None:
                response = attempt.response
            if attempt.output is not None:
                if self._recorder is not None:
                    self._recorder.capture(call.digest, response)
                return _result(call, attempt.output, "live", usage, repaired=repaired)
            if attempt.retryable and not retried:
                retried = True
                continue
            if attempt.validation_error is not None and not repaired:
                correction = (
                    f"Validation failed: {attempt.validation_error}. Return ONLY corrected JSON."
                )
                if isinstance(call.prompt, Prompt):
                    correction = f"{call.prompt.instructions}\n{correction}"
                messages = [
                    {"role": "system", "content": correction},
                    call.messages[-1],
                ]
                repaired = True
                continue
            if self._usage is not None and (response is None or attempt.budget_exhausted):
                raise ReplayMiss(call.digest)
            if self._recorder is not None and isinstance(call.prompt, Prompt):
                self._recorder.capture(call.digest, response)
            return self._offline(
                call, fallback=True, usage=usage, budget_exhausted=attempt.budget_exhausted
            )

    async def _dispatch(
        self, client: OllamaChat, call: _Call, messages: list[JsonObject], *, repaired: bool
    ) -> _Attempt:
        async with _live_slot() as acquired:
            if not acquired:
                return _Attempt()
            # UTF-8 bytes conservatively bound ordinary input tokens; allow chat framing.
            input_limit = len(json.dumps(messages, ensure_ascii=False).encode()) + 64
            maximum = self._cost(input_limit, call.cap)
            reservation = self._budget.reserve(
                call.context.session_id, maximum, now=self._clock.now()
            )
            if reservation is None:
                return _Attempt(budget_exhausted=True)
            return await self._paid_call(
                client,
                call,
                messages,
                reservation,
                repaired=repaired,
                input_limit=input_limit,
                maximum=maximum,
            )

    async def _paid_call(  # noqa: PLR0913
        self,
        client: OllamaChat,
        call: _Call,
        messages: list[JsonObject],
        reservation: str,
        *,
        repaired: bool,
        input_limit: int,
        maximum: Decimal,
    ) -> _Attempt:
        started = perf_counter()
        response: ChatResult | None = None
        invalid_response = False
        attempt = _Attempt(usage=_Usage(cost=maximum))
        try:
            response = await client.chat_async(
                messages,
                model=call.model,
                options={"temperature": 0, "num_predict": call.cap},
                transport=self._transport,
            )
            tokens_in = response.input_tokens if response.input_tokens is not None else input_limit
            tokens_out = response.output_tokens if response.output_tokens is not None else call.cap
            usage = _Usage(
                tokens_in,
                tokens_out,
                round(response.latency_seconds * 1000),
                self._cost(tokens_in, tokens_out),
            )
            attempt = _Attempt(usage=usage)
            attempt = self._validate(call, response.text, usage)
            return attempt
        except OllamaChatError as error:
            invalid_response = error.invalid_response
            status = error.status_code or 0
            latency = round((perf_counter() - started) * 1000)
            retryable = error.timed_out or status == 429 or 500 <= status <= 599  # noqa: PLR2004
            # An ambiguous failure may already have incurred spend without token counts.
            usage = _Usage(latency_ms=latency, cost=maximum if status == 0 else Decimal(0))
            attempt = _Attempt(usage=usage, retryable=retryable)
            return attempt
        finally:
            if self._usage is not None:
                self._usage.live_calls += 1
                self._usage.latency_samples_ms.append(round((perf_counter() - started) * 1000))
                self._usage.input_tokens += attempt.usage.input_tokens
                self._usage.output_tokens += attempt.usage.output_tokens
                self._usage.cost += attempt.usage.cost
                self._usage.json_failures += int(
                    invalid_response or attempt.validation_error is not None
                )
            self._budget.settle(reservation, attempt.usage.cost)
            self._audit(
                call,
                "live",
                attempt.usage,
                response.text if response is not None else None,
                valid=attempt.output is not None,
                repaired=repaired,
                fallback=attempt.output is None,
            )

    def _cost(self, input_tokens: int, output_tokens: int) -> Decimal:
        return (
            input_tokens * self._settings.llm_input_usd_per_million_tokens
            + output_tokens * self._settings.llm_output_usd_per_million_tokens
        ) / _MILLION

    def _validate(self, call: _Call, text: str, usage: _Usage) -> _Attempt:
        try:
            output = parse_output(text, call.prompt.output_model)
        except ModelOutputError as error:
            return _Attempt(usage=usage, validation_error=str(error), response=text)
        if call.data is not None:
            output = self._proposals.check(output, call.data, call.context)
        return _Attempt(usage=usage, output=output, response=text)

    def _offline(
        self,
        call: _Call,
        *,
        fallback: bool,
        usage: _Usage = _Usage(),
        budget_exhausted: bool = False,
    ) -> ChatModelResult:
        if self._usage is not None:
            self._usage.fallbacks += int(fallback)
        if isinstance(call.prompt, TextPrompt):
            output = call.prompt.fallback
        else:
            assert call.data is not None  # noqa: S101
            proposal = self._proposals.offline(call.data, call.context)
            output = self._proposals.check(proposal, call.data, call.context) or proposal
        self._audit(
            call,
            "offline",
            _Usage(),
            output.model_dump_json(by_alias=True),
            valid=not fallback,
            fallback=fallback,
        )
        return _result(
            call, output, "offline", usage, fallback=fallback, budget_exhausted=budget_exhausted
        )

    def _audit(  # noqa: PLR0913
        self,
        call: _Call,
        mode: dto.LlmMode,
        usage: _Usage,
        text: str | None,
        *,
        valid: bool,
        repaired: bool = False,
        fallback: bool = False,
    ) -> None:
        if self._recorder is not None and mode == "live":
            self._recorder.count_call(usage.cost, usage.input_tokens, usage.output_tokens)
        if not call.context.persist_judgment:
            return
        record = JudgmentRecord(
            dto.Judgment(
                id=uuid4().hex,
                subject=call.context.subject,
                recorded_at=self._clock.now(),
                prompt=call.prompt.id,
                hash=call.digest,
                mode=mode,
                fallback=fallback,
                latency_ms=usage.latency_ms,
                cost_usd=float(usage.cost),
                valid=valid,
                repaired=repaired,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
            ),
            call.model,
            text.encode() if text is not None else None,
            call.context.event_ids,
        )
        if (deferred := deferred_judgments.get()) is None:
            self._judgments.record(record)
        else:
            deferred.append(lambda: self._judgments.record(record))
        _LOG.info(
            "%s",
            json.dumps(
                {
                    "prompt": call.prompt.id,
                    "input_hash": call.digest,
                    "mode": mode,
                    "latency_ms": usage.latency_ms,
                    "input_tokens": usage.input_tokens,
                    "output_tokens": usage.output_tokens,
                    "cost_usd": float(usage.cost),
                    "valid": valid,
                    "repaired": repaired,
                    "fallback": fallback,
                },
                sort_keys=True,
            ),
        )


def _result(  # noqa: PLR0913
    call: _Call,
    output: models.Output,
    mode: dto.LlmMode,
    usage: _Usage,
    *,
    fallback: bool = False,
    repaired: bool = False,
    budget_exhausted: bool = False,
) -> ChatModelResult:
    return ChatModelResult(
        output=output.model_dump(mode="json", by_alias=True),
        trace=dto.LlmCall(
            prompt=call.prompt.id,
            hash=call.digest,
            mode=mode,
            fallback=fallback,
            latency_ms=usage.latency_ms,
            cost_usd=float(usage.cost),
        ),
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        valid=not fallback,
        repaired=repaired,
        budget_exhausted=budget_exhausted,
    )
