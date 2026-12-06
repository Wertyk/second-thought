"""Compare first-attempt extraction validity and cost across Ollama chat settings."""

import json
from collections import Counter
from dataclasses import asdict, dataclass
from decimal import Decimal
from math import ceil, inf
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.llm.ollama_chat import ChatResult, OllamaChat, OllamaChatError

type Channel = Literal["prompt JSON", "tool call"]
type SmokeThink = Literal[False, "low"]
type NonEmpty = Annotated[str, StringConstraints(min_length=1)]

_SNIPPETS = (
    "WhatsApp, customer: Please deliver order C-104 to 18 Juniper Walk starting Monday. "
    "The old address on Harbor Lane is still my billing address.",
    "Call, customer: I moved from Alder Bay to Fernbridge last April. "
    "My deliveries have been going to Fernbridge since the move.",
    "Email, customer: My dashboard says I am Silver, but I think I earned Gold in November. "
    "Could you check?",
    "Operator note: Customer confirmed a sesame allergy. Kitchen acknowledged the change "
    "and removed the tahini from today's order.",
    "WhatsApp, customer: I want a refund to my original payment method for the two "
    "cracked mugs in order M-82. The third mug arrived fine.",
    "Call, customer: I won't be at the office tomorrow. My neighbor can accept the "
    "package after 4 pm, but only if the driver calls first.",
    "Email, customer: Stop SMS notifications from January 3. Email updates are fine. "
    "Please keep my weekly order active.",
    "Operator note: Courier scanned parcel P-36 as delivered at 12:41. Customer reports "
    "their locker was empty when they opened it.",
    "WhatsApp, customer: Maybe I'll be in Glasshaven for the winter. For now please "
    "keep sending the boxes to my address in Brook Hollow.",
    "Call, customer: I'm lactose intolerant, but oat milk is fine. My partner still "
    "wants regular milk in their box.",
    "Email, customer: Your Nov 8 receipt shows two charges of 19.50. My bank reversed "
    "one yesterday, so I no longer need a refund.",
    "Operator note: Agent verified the replacement lamp left the warehouse on "
    "December 4. The tracking page still says label created.",
    "WhatsApp, customer: Can you put my deliveries on hold from Dec 24 to Jan 2? "
    "I still want the box scheduled for Jan 3.",
    "Call, customer: I didn't receive the blue kettle. The parcel only had filters. "
    "Please send the kettle, and don't cancel the order.",
    "Email, customer: Starting with my next shipment, use the name Alex Rowan. "
    "The account should stay under River Lantern Studio.",
    "Operator note: Customer's building manager said the west entrance will be locked "
    "until Friday. Driver reported that the east door was open this morning.",
    "WhatsApp, customer: I might have selected the annual plan by mistake last night. "
    "I definitely want monthly billing from now on.",
    "Call, customer: The receipt says my pickup is on Tuesday, but your text said "
    "Wednesday. I can make either day before noon.",
    "Email, customer: Never substitute almonds in my order. Cashews are okay if the "
    "pistachios run out. This only applies to the gift box.",
    "Operator note: Call disconnected after the greeting. Customer left no request.",
)

_TOOL_NAME = "submit_claims"
_DEFAULT_ALIAS = "deepseek-v4.1-flash:cloud"
_DATED_TAG = "deepseek-v4.1-flash:1017-cloud"
_REPORT_PATH = Path("var/llm-smoke.json")
_TOKENS_PER_MILLION = 1_000_000
_RECOMMENDATION_RULE = "Highest validity first, then lowest p95 and p50 wall-clock latency."


class _ExtractionModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _ValidTime(_ExtractionModel):
    kind: Literal["unspecified", "at", "from", "until", "interval"]
    expression: NonEmpty | None


class _Claim(_ExtractionModel):
    attribute: NonEmpty
    value: NonEmpty
    polarity: Literal["affirmed", "negated"]
    basis: Literal["customer_report", "agent_observation", "third_party_report"]
    hedge: Literal["certain", "tentative"]
    valid_time: _ValidTime
    evidence_quote: NonEmpty


class _Claims(_ExtractionModel):
    claims: list[_Claim]


_SCHEMA = _Claims.model_json_schema()
_SYSTEM_PROMPT = (
    "Extract explicit customer-support claims, preferences, and requests from the snippet. "
    "Use short snake_case attributes and string values. Capture negations separately. "
    "Use customer_report, agent_observation, or third_party_report for the source of each claim. "
    "Set hedge to tentative for uncertain statements and certain for unqualified statements. "
    "Use the original time expression or use kind unspecified with expression null. "
    "Copy each non-empty evidence_quote verbatim from the snippet, including case and punctuation. "
    "Return an empty claims list if there are no relevant claims."
)
_JSON_PROMPT = (
    "Return one JSON object with no prose or Markdown. Use this JSON Schema: "
    + json.dumps(_SCHEMA, separators=(",", ":"))
)
_TOOL_PROMPT = f"Submit the claims in exactly one {_TOOL_NAME} tool call."


@dataclass(frozen=True, slots=True)
class _Configuration:
    channel: Channel
    think: SmokeThink


_CONFIGURATIONS = (
    _Configuration("prompt JSON", False),
    _Configuration("prompt JSON", "low"),
    _Configuration("tool call", False),
    _Configuration("tool call", "low"),
)


@dataclass(frozen=True, slots=True)
class _Observation:
    response: ChatResult | None
    valid: bool
    error: str | None = None


@dataclass(frozen=True, slots=True)
class _RunSummary:
    channel: Channel
    think: SmokeThink
    attempts: int
    valid: int
    validity_rate: float
    p50_seconds: float | None
    p95_seconds: float | None
    input_tokens: int
    output_tokens: int
    usage_responses: int
    estimated_cost_usd: Decimal
    errors: dict[str, int]


@dataclass(frozen=True, slots=True)
class _ModelPin:
    tag: str
    evidence: str


def valid_extraction(response: ChatResult, snippet: str, channel: Channel) -> bool:
    """Score only the assigned channel and require every quote to appear verbatim."""
    try:
        if channel == "prompt JSON":
            if response.tool_calls:
                return False
            extraction = _Claims.model_validate_json(response.text)
        else:
            if len(response.tool_calls) != 1 or response.tool_calls[0].name != _TOOL_NAME:
                return False
            arguments = response.tool_calls[0].arguments
            extraction = (
                _Claims.model_validate_json(arguments)
                if isinstance(arguments, str)
                else _Claims.model_validate(arguments)
            )
    except ValidationError:
        return False
    return all(
        claim.evidence_quote.strip() and claim.evidence_quote in snippet
        for claim in extraction.claims
    )


def _choose_local_model(client: OllamaChat) -> _ModelPin:
    tags = client.local_tags()
    model = client.model
    if model == _DEFAULT_ALIAS:
        alias_digest = tags.get(model)
        dated_digest = tags.get(_DATED_TAG)
        if alias_digest not in (None, "") and dated_digest not in (None, ""):
            if alias_digest == dated_digest:
                return _ModelPin(_DATED_TAG, "matching /api/tags manifest digests")
            return _ModelPin(model, "dated tag has a different /api/tags manifest digest")

        alias = client.show_local_model(model)
        dated = client.show_local_model(_DATED_TAG)
        if alias is not None and dated is not None and alias.get("model_info"):
            comparable_fields = ("model_info", "capabilities", "thinking")
            if all(alias.get(field) == dated.get(field) for field in comparable_fields):
                return _ModelPin(_DATED_TAG, "matching /api/show metadata for both tags")
    if model in tags:
        return _ModelPin(model, "listed by /api/tags")
    if client.show_local_model(model) is not None:
        return _ModelPin(model, "available via /api/show")
    raise OllamaChatError("The configured cloud tag was absent from /api/tags and /api/show.")


def _observe(
    client: OllamaChat, model: str, configuration: _Configuration, snippet: str
) -> _Observation:
    tool: list[dict[str, object]] | None = None
    instruction = _JSON_PROMPT
    if configuration.channel == "tool call":
        instruction = _TOOL_PROMPT
        tool = [
            {
                "type": "function",
                "function": {
                    "name": _TOOL_NAME,
                    "description": "Submit the extracted customer-support claims.",
                    "parameters": _SCHEMA,
                },
            }
        ]
    try:
        response = client.chat(
            [
                {"role": "system", "content": f"{_SYSTEM_PROMPT}\n{instruction}"},
                {"role": "user", "content": snippet},
            ],
            model=model,
            think=configuration.think,
            tools=tool,
            options={"temperature": 0},
        )
    except OllamaChatError as error:
        return _Observation(None, False, str(error))
    return _Observation(response, valid_extraction(response, snippet, configuration.channel))


def _summarize(
    configuration: _Configuration, observations: list[_Observation], settings: Settings
) -> _RunSummary:
    responses = [item.response for item in observations if item.response is not None]
    latencies = sorted(response.latency_seconds for response in responses)
    input_tokens = sum(response.input_tokens or 0 for response in responses)
    output_tokens = sum(response.output_tokens or 0 for response in responses)
    cost = (
        input_tokens * settings.llm_input_usd_per_million_tokens
        + output_tokens * settings.llm_output_usd_per_million_tokens
    ) / _TOKENS_PER_MILLION
    valid = sum(item.valid for item in observations)
    return _RunSummary(
        channel=configuration.channel,
        think=configuration.think,
        attempts=len(observations),
        valid=valid,
        validity_rate=valid / len(observations),
        p50_seconds=median(latencies) if latencies else None,
        p95_seconds=latencies[ceil(0.95 * len(latencies)) - 1] if latencies else None,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        usage_responses=sum(
            response.input_tokens is not None and response.output_tokens is not None
            for response in responses
        ),
        estimated_cost_usd=cost,
        errors=dict(Counter(item.error for item in observations if item.error is not None)),
    )


def _recommendation_rank(run: _RunSummary) -> tuple[float, float, float]:
    p95 = run.p95_seconds if run.p95_seconds is not None else inf
    p50 = run.p50_seconds if run.p50_seconds is not None else inf
    return -run.validity_rate, p95, p50


def _format_seconds(latency: float | None) -> str:
    return f"{latency:.3f}" if latency is not None else "n/a"


def _print_report(
    settings: Settings, pin: _ModelPin, runs: list[_RunSummary], recommended: _RunSummary | None
) -> None:
    print(f"Ollama smoke | {settings.llm_endpoint} | {pin.tag} | {len(_SNIPPETS)} prompts per arm")
    print(
        f"Rates per 1M tokens: ${settings.llm_input_usd_per_million_tokens} input, "
        f"${settings.llm_output_usd_per_million_tokens} output"
    )
    print(
        f"{'Channel':<12} {'Think':<5} {'Valid JSON':>14} {'p50 (s)':>8} {'p95 (s)':>8} "
        f"{'Input':>7} {'Output':>7} {'Est. USD':>9} {'Errors':>6}"
    )
    for run in runs:
        validity = f"{run.valid}/{run.attempts} ({run.validity_rate:.0%})"
        print(
            f"{run.channel:<12} {json.dumps(run.think):<5} {validity:>14} "
            f"{_format_seconds(run.p50_seconds):>8} {_format_seconds(run.p95_seconds):>8} "
            f"{run.input_tokens:>7} {run.output_tokens:>7} "
            f"{run.estimated_cost_usd:>9.6f} {sum(run.errors.values()):>6}"
        )
        if run.usage_responses < run.attempts:
            print(f"  Token counts received for {run.usage_responses}/{run.attempts} requests.")
        for error, count in run.errors.items():
            print(f"  {count} request(s): {error}")
    print(f"Recommendation rule: {_RECOMMENDATION_RULE}")
    if recommended is not None:
        print(f"Recommended JSON channel: {recommended.channel}")
        print(f"Recommended think setting: {json.dumps(recommended.think)}")
    else:
        print("No channel or think recommendation: all extractions were invalid.")
    print(f"Model tag to pin: {pin.tag} ({pin.evidence})")
    print(f"JSON report: {_REPORT_PATH}")


def run_smoke(settings: Settings, *, transport: httpx.BaseTransport | None = None) -> int:
    """Run the same 20 snippets in every arm, rotating the order within each snippet."""
    rates = (settings.llm_input_usd_per_million_tokens, settings.llm_output_usd_per_million_tokens)
    if any(not rate.is_finite() or rate < 0 for rate in rates):
        raise OllamaChatError("Ollama token rates must be finite and nonnegative.")

    observations: dict[_Configuration, list[_Observation]] = {
        configuration: [] for configuration in _CONFIGURATIONS
    }
    with OllamaChat(settings, transport=transport) as client:
        pin = (
            _choose_local_model(client)
            if settings.llm_endpoint == "local_daemon"
            else _ModelPin(client.model, "configured direct model")
        )
        for index, snippet in enumerate(_SNIPPETS):
            start = index % len(_CONFIGURATIONS)
            order = _CONFIGURATIONS[start:] + _CONFIGURATIONS[:start]
            for configuration in order:
                observations[configuration].append(
                    _observe(client, pin.tag, configuration, snippet)
                )

    runs = [_summarize(config, samples, settings) for config, samples in observations.items()]
    best = min(runs, key=_recommendation_rank)
    recommended = best if best.valid else None
    report = {
        "endpoint": settings.llm_endpoint,
        "samples_per_configuration": len(_SNIPPETS),
        "model_pin": asdict(pin),
        "input_usd_per_million_tokens": rates[0],
        "output_usd_per_million_tokens": rates[1],
        "runs": [asdict(run) for run in runs],
        "recommendation_rule": _RECOMMENDATION_RULE,
        "recommended": (
            {"channel": recommended.channel, "think": recommended.think} if recommended else None
        ),
    }
    _REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=_REPORT_PATH.parent) as temp_dir:
        report_file = Path(temp_dir) / _REPORT_PATH.name
        report_file.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
        report_file.replace(_REPORT_PATH)
    _print_report(settings, pin, runs, recommended)
    return int(recommended is None or any(run.errors for run in runs))
