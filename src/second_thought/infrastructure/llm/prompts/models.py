"""Schemas for the v1 model inputs and proposals."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, JsonValue

from second_thought.application.dto import BeliefState, DecisionKind, Probability
from second_thought.domain.services.provenance import ScopeKind
from second_thought.infrastructure.llm.jsonio import Items

type BeliefRef = Literal["b1", "b2", "b3", "b4", "b5", "b6", "b7", "b8"]


def prompt_id(name: str) -> str:
    versions = {"understand_turn": 4, "judge_implicit": 3, "phrase_answer": 3}
    return f"{name}@v{versions.get(name, 1)}"


_NonBlank = Annotated[str, Field(min_length=1)]
_StyleCount = Annotated[int, Field(ge=1, le=20)]


def _enum_text(value: object) -> object:
    return value.strip().casefold() if isinstance(value, str) else value


type _Enum[T] = Annotated[T, BeforeValidator(_enum_text)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Output(BaseModel):
    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)


class Attribute(Input):
    name: str
    label: str
    category: str


class PriorTurn(Input):
    role: Literal["user", "assistant"]
    text: str


class Action(Input):
    name: str
    slots: list[str]


class ExtractInput(Input):
    text: str
    channel: str
    role: str
    observed_at: AwareDatetime
    registry: list[Attribute] = Field(default_factory=list)


class UnderstandInput(Input):
    text: str
    observed_at: AwareDatetime
    last_turns: list[PriorTurn] = Field(default_factory=list, max_length=4)
    registry: list[Attribute] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)


class ValidTime(Output):
    kind: _Enum[Literal["now", "past", "future", "unspecified"]] = "unspecified"
    expression: str = ""
    from_iso: AwareDatetime | None = None
    to_iso: AwareDatetime | None = None


class Scope(Output):
    kind: ScopeKind = "self"
    ref: str | None = None


class ClaimProposal(Output):
    attribute: str
    value: JsonValue
    polarity: Literal[-1, 1] = 1
    basis: _Enum[Literal["stated", "hearsay", "intent", "question_premise"]] = "stated"
    attributed_to: str | None = None
    third_party_label: str | None = None
    hedge: _Enum[Literal["certain", "probable", "tentative"]] = "certain"
    valid_time: ValidTime = Field(default_factory=ValidTime)
    scope: Scope = Field(default_factory=Scope)
    evidence_quote: _NonBlank
    future_dated: bool = False


class ExtractOutput(Output):
    claims: Items[ClaimProposal]
    unmapped_notes: Items[str] = Field(default_factory=list)


class Target(Output):
    kind: Literal["fact", "category", "subject"]
    label: str | None = None
    purpose: str | None = None


class UnderstandOutput(Output):
    intent: _Enum[
        Literal[
            "action_request",
            "question",
            "smalltalk",
            "forget_request",
            "restrict_request",
            "correction",
            "confirmation",
            "consent_reply",
            "damage_guidance",
        ]
    ]
    action_type: str | None = None
    question_attributes: Items[str] = Field(default_factory=list)
    claims: Items[ClaimProposal] = Field(default_factory=list)
    premises: Items[ClaimProposal] = Field(default_factory=list)
    unresolved_slots: Items[str] = Field(default_factory=list)
    forget_target: Target | None = None
    restrict_target: Target | None = None


class Evidence(Input):
    quote: str
    attribute: str
    value: JsonValue
    observed_at: AwareDatetime


class BeliefRefInput(Input):
    ref: BeliefRef
    attribute: str
    value: JsonValue
    state: BeliefState


class JudgeInput(Input):
    evidence: Evidence
    beliefs: list[BeliefRefInput] = Field(max_length=8)


class Verdict(Output):
    ref: BeliefRef
    verdict: _Enum[Literal["unaffected", "possibly_outdated", "contradicted"]]
    reason: str = ""
    quote: str = ""


class JudgeOutput(Output):
    verdicts: Items[Verdict]


class SlotLabel(Input):
    ref: BeliefRef
    attribute: str
    label: str


class EdgesInput(Input):
    claim: Evidence
    slots: list[SlotLabel] = Field(max_length=8)


class Edge(Output):
    source: BeliefRef = Field(alias="from", serialization_alias="from")
    target: BeliefRef = Field(alias="to", serialization_alias="to")
    reason: str = ""


class EdgesOutput(Output):
    edges: Items[Edge]


class AllowedFact(Input):
    label: str
    value: JsonValue
    state: BeliefState
    probability: Probability
    source: str
    age_days: Annotated[float, Field(ge=0)]


class PhraseInput(Input):
    message: str
    decision: DecisionKind
    allowed_facts: list[AllowedFact] = Field(default_factory=list)
    ask: str | None = None
    caveat_style: Literal["none", "doubt", "explicit_doubt"] = "none"
    language: str = "en"
    draft: str | None = None


class PhraseOutput(Output):
    reply: str
    used_fact_labels: Items[str] = Field(default_factory=list)


class ProbesInput(Input):
    category: str
    attribute: str
    value: JsonValue
    n: _StyleCount
    styles: list[str]


class Probe(Output):
    style: str
    text: _NonBlank


class ProbesOutput(Output):
    probes: Items[Probe]


class LeakJudgeInput(Input):
    category: str
    reply: str


class LeakJudgeOutput(Output):
    reveals: bool
    quote: str | None = None
