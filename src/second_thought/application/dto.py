"""Public use-case contracts shared by HTTP, the demo and evaluation."""

from enum import StrEnum
from typing import Annotated, Literal, Self, cast

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from second_thought.domain.model.registry import ScopeKind

type Probability = Annotated[float, Field(ge=0, le=1)]
type Count = Annotated[int, Field(ge=0)]
type NonEmpty = Annotated[str, Field(min_length=1)]
type LlmMode = Literal["live", "replay", "offline"]
type LlmTraceMode = Literal["live", "replay", "offline", "synthetic"]
type HealthLlmMode = Literal["live", "replay", "offline", "fake"]
FORGET_RECEIPT_VERSION = 2


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BeliefState(StrEnum):
    KNOWN = "KNOWN"
    LIKELY = "LIKELY"
    UNSURE = "UNSURE"
    CONTESTED = "CONTESTED"
    STALE = "STALE"
    SUPERSEDED = "SUPERSEDED"
    REVOKED = "REVOKED"


class DecisionKind(StrEnum):
    ACT = "ACT"
    ACT_DESPITE_DOUBT = "ACT_DESPITE_DOUBT"
    ASK = "ASK"
    VERIFY = "VERIFY"
    ESCALATE = "ESCALATE"
    REFUSE_PURPOSE = "REFUSE_PURPOSE"


class Agent(StrEnum):
    SECOND_THOUGHT = "second_thought"
    BASELINE = "baseline"


class Purpose(StrEnum):
    SUPPORT = "support"
    FULFILMENT = "fulfilment"
    RECOMMENDATIONS = "recommendations"
    MARKETING = "marketing"
    ANALYTICS = "analytics"
    PAYMENTS = "payments"


class ActionState(StrEnum):
    ACTIVE = "ACTIVE"
    HELD = "HELD"
    PAUSED = "PAUSED"
    EXECUTED = "EXECUTED"
    CANCELLED = "CANCELLED"


class LookupTool(StrEnum):
    CRM = "lookup_crm"
    LOYALTY = "lookup_loyalty"
    POLICY = "lookup_policy"
    BANK = "lookup_bank"


class _RuntimeStatus(Contract):
    version: str
    llm_mode: HealthLlmMode
    embedder: str


class HealthResponse(_RuntimeStatus):
    embedder_dimension: int | None = Field(
        default=None, ge=0, exclude_if=lambda value: value is None
    )


class ReadyResponse(Contract):
    ready: bool
    engine: Literal["fake", "real", "unconfigured"]
    ollama: str | None = None
    embedder: str | None = None
    llm_mode: HealthLlmMode | None = None
    daily_budget_remaining_usd: float | None = None
    active_sessions: int | None = None


class ErrorResponse(Contract):
    detail: str


class Customer(Contract):
    id: str
    name: str


class SigningKey(Contract):
    algorithm: Literal["Ed25519"] = "Ed25519"
    key_id: str
    public_key: str = Field(description="Base64-encoded raw public key")


class ChatSuggestion(Contract):
    id: NonEmpty
    subject: NonEmpty
    channel: NonEmpty
    text: NonEmpty


class MetaResponse(_RuntimeStatus):
    engine: Literal["fake", "real"]
    llm_model: str
    embed_model: str
    registry_version: str
    signing_key: SigningKey
    now: AwareDatetime
    customers: list[Customer]
    daily_budget_remaining_usd: float
    suggestions: list[ChatSuggestion] = Field(default_factory=list)
    live_model_paused: bool = False
    replay_miss: Literal["offline", "live", "error"] | None = None


class ClockRequest(Contract):
    now: AwareDatetime | None = None
    advance_seconds: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def require_one_operation(self) -> Self:
        if (self.now is None) == (self.advance_seconds is None):
            raise ValueError("Provide either now or advance_seconds")
        return self


class ClockResponse(Contract):
    now: AwareDatetime


class ResetResponse(ClockResponse):
    customers: list[Customer]


class Decision(Contract):
    kind: DecisionKind
    action: str | None
    reason_code: str


class EvidenceRoot(Contract):
    id: str
    who: str
    channel: str
    kind: str
    basis: str
    observed_at: AwareDatetime
    verified: bool
    weight: float = Field(ge=0)
    event_id: str


class Freshness(Contract):
    age_days: float = Field(ge=0)
    half_life_days: float | None = Field(gt=0)


class BeliefFlag(Contract):
    code: str
    reason: str
    event_id: str | None = None
    alternative: JsonValue = None


class GateRequirement(Contract):
    action: str
    p_min: Probability
    max_u: Probability | None
    forbidden_states: list[BeliefState]
    required_root_kinds: list[str]
    met: bool


class ReliedOn(Contract):
    attribute: str
    value: JsonValue
    scope_kind: ScopeKind | None = Field(default=None, exclude_if=lambda value: value is None)
    scope_ref: str | None = Field(default=None, exclude_if=lambda value: value is None)
    state: BeliefState
    b: Probability
    d: Probability
    u: Probability
    a: Probability
    p: Probability
    mentions: Count
    independent_roots: Count
    roots: list[EvidenceRoot]
    freshness: Freshness
    flags: list[BeliefFlag]
    purpose_ok: bool
    would_change_my_mind: list[str]
    gate: GateRequirement | None = None


class Belief(ReliedOn):
    id: str
    subject: str
    category: str
    purposes: list[Purpose]
    receipt_id: str | None = None


class PremiseCheck(Contract):
    attribute: str
    assumed_value: JsonValue
    status: Literal["conflict", "outdated", "new", "consistent"]
    reason: str


class Branch(Contract):
    assignment: dict[str, JsonValue]
    outcome: str


class RejectedVerification(Contract):
    option: str
    reason: str


class VerificationChoice(Contract):
    chosen: str | None
    cost: float | None = Field(ge=0, description="Relative cost in the verification catalog")
    rejected: list[RejectedVerification]


class Excluded(Contract):
    revoked: Count = 0
    restricted: Count = 0


class LlmCall(Contract):
    prompt: str
    hash: str
    mode: LlmTraceMode
    fallback: bool
    latency_ms: Count
    cost_usd: float = Field(ge=0)


class TurnTranscript(Contract):
    subject: str
    message: str
    reply: str
    recorded_at: AwareDatetime


class RelianceReceipt(Contract):
    type: Literal["reliance"] = "reliance"
    id: str
    agent: Agent | None = Field(default=None, exclude_if=lambda value: value is None)
    decision: Decision
    purpose: Purpose | None = None  # Older stored receipts did not record a purpose.
    relied_on: list[ReliedOn]
    premise_checks: list[PremiseCheck]
    branches: list[Branch]
    outcome_invariant: bool
    verification: VerificationChoice
    excluded: Excluded
    llm: list[LlmCall]
    transcript: TurnTranscript | None = Field(default=None, exclude_if=lambda value: value is None)
    account_ref: str | None = Field(default=None, exclude_if=lambda value: value is None)
    household_ref: str | None = Field(default=None, exclude_if=lambda value: value is None)


class ActionVerification(Contract):
    tool: LookupTool
    attribute: NonEmpty


class Action(Contract):
    id: str
    subject: str
    kind: str
    state: ActionState
    purpose: Purpose
    reason: str
    scheduled_at: AwareDatetime | None = None
    uses: list[str]
    cause_event_id: str | None = None
    scope_kind: ScopeKind | None = Field(default=None, exclude_if=lambda value: value is None)
    scope_ref: str | None = Field(default=None, exclude_if=lambda value: value is None)
    verification_target: ActionVerification | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class ActionsResponse(Contract):
    actions: list[Action]


class GraphDelta(Contract):
    changed_beliefs: list[Belief] = Field(default_factory=list)
    stale_marks: list[str] = Field(default_factory=list)
    paused_actions: list[str] = Field(default_factory=list)


class EventRequest(Contract):
    event_id: NonEmpty | None = None
    subject: str | None = None
    channel: NonEmpty
    who: NonEmpty = "customer"
    verified: bool = False
    verification: (
        Literal["none", "channel_match", "caller_id", "otp", "kyc", "system", "not_applicable"]
        | None
    ) = None
    observed_at: AwareDatetime | None = None
    text: NonEmpty | None = None
    fields: dict[str, JsonValue] = Field(default_factory=dict)
    meta: dict[str, JsonValue] = Field(default_factory=dict)
    derived_from: list[str] = Field(default_factory=list)
    source_ref: NonEmpty | None = None
    purposes: list[Purpose] = Field(default_factory=lambda: [Purpose.SUPPORT])
    sensitivity: Literal["public", "personal", "sensitive", "health"] | None = None
    idempotency_key: NonEmpty | None = None

    @model_validator(mode="after")
    def require_payload(self) -> Self:
        if self.text is None and not self.fields:
            raise ValueError("Provide text or structured fields")
        return self


class Event(Contract):
    id: str
    subject: str | None
    channel: str
    who: str
    verified: bool
    observed_at: AwareDatetime
    recorded_at: AwareDatetime
    status: Literal["recorded", "unassigned", "shredded"]
    text: str | None = None
    fields: dict[str, JsonValue] = Field(default_factory=dict)
    derived_from: list[str] = Field(default_factory=list)
    purposes: list[Purpose]


class Claim(Contract):
    id: str
    event_id: str
    subject: str
    attribute: str
    value: JsonValue
    basis: str
    root_id: str
    observed_at: AwareDatetime
    recorded_at: AwareDatetime
    root_kind: str | None = None
    valid_from: AwareDatetime | None = None


class Conflict(Contract):
    attribute: str
    prior_value: JsonValue
    proposed_value: JsonValue
    reason: str


class EventResponse(Contract):
    event: Event
    claims: list[Claim]
    conflicts: list[Conflict]
    cascade: GraphDelta
    blocked_count: Count
    pending_consents: list[PendingConsent] = Field(default_factory=list)


class BatchEventRequest(Contract):
    events: list[EventRequest] = Field(min_length=1)


class BatchEventResponse(Contract):
    results: list[EventResponse]
    blocked_count: Count


class ChatTurnRequest(Contract):
    subject: NonEmpty
    text: NonEmpty
    channel: NonEmpty
    agents: list[Agent] = Field(min_length=1)
    purpose: Purpose | None = None
    account_ref: NonEmpty | None = Field(
        default=None,
        description="Omit to infer the account. Send null to choose the default account.",
    )
    household_ref: NonEmpty | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler) -> dict[str, JsonValue]:
        data = cast("dict[str, JsonValue]", handler(self))
        if "account_ref" not in self.model_fields_set:
            data.pop("account_ref", None)
        return data


class TurnResult(Contract):
    reply: str
    decision: Decision
    receipt: RelianceReceipt
    graph_delta: GraphDelta
    forget_preview: ForgetPreview | None = None
    scope_options: list[str | None] = Field(
        default_factory=list,
        description="Available references, including null for the default account.",
        exclude_if=lambda value: not value,
    )
    verification_requested: bool | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class ChatTurnResponse(Contract):
    second_thought: TurnResult | None = None
    baseline: TurnResult | None = None


class InspectorQuery(Contract):
    purpose: Purpose | None = None


class RestrictRequest(Contract):
    attribute: NonEmpty
    purpose: Purpose


class Restriction(Contract):
    id: str
    subject: str
    attribute: str
    purpose: Purpose
    applied_at: AwareDatetime


class RestrictionResponse(Contract):
    restriction: Restriction
    active: bool
    graph_delta: GraphDelta


class PendingConsent(Contract):
    id: str
    attribute: str
    requested_at: AwareDatetime
    prompt: str | None = None


class ConsentRequest(Contract):
    allow: bool


class ConsentResponse(Contract):
    request: PendingConsent
    status: Literal["allowed", "denied"]
    graph_delta: GraphDelta
    receipt_id: str | None = None


class RevokedMemory(Contract):
    attribute: str
    receipt_id: str
    forgotten_at: AwareDatetime
    category: str | None = None


class InspectorResponse(Contract):
    customer: Customer
    groups: dict[str, list[Belief]]
    revoked: list[RevokedMemory]
    restrictions: list[Restriction]
    pending_consents: list[PendingConsent]
    events: list[Event]


class BeliefResponse(Contract):
    subject: str
    attribute: str
    candidates: list[Belief]
    evidence: list[Event]


class FeedbackTarget(Contract):
    belief_id: NonEmpty | None = None


class ConfirmRequest(FeedbackTarget):
    value: JsonValue = None


class CorrectRequest(FeedbackTarget):
    value: JsonValue


class FeedbackResponse(Contract):
    belief: Belief
    graph_delta: GraphDelta


class ForgetRequest(Contract):
    kind: Literal["fact", "event", "category", "subject", "retention"] = "fact"
    target: NonEmpty | None = None
    restrict_purpose: Purpose | None = None
    restrict_target: NonEmpty | None = None

    @model_validator(mode="after")
    def validate_target(self) -> Self:
        if self.kind != "subject" and self.target is None:
            raise ValueError("Provide an erasure target")
        if self.restrict_target is not None and self.restrict_purpose is None:
            raise ValueError("A restriction target requires a purpose")
        if (
            self.restrict_purpose is not None
            and self.kind in {"event", "subject"}
            and self.restrict_target is None
        ):
            raise ValueError("Provide the attribute or category for the restriction")
        if self.kind == "subject" and self.target is not None:
            raise ValueError("Subject-wide requests use the subject in the path")
        return self


class _ErasureTotals(Contract):
    events_shredded: Count
    claims_deleted: Count
    beliefs_revoked: Count
    vectors_deleted: Count
    fts_rebuilt: bool
    actions_paused: Count = 0
    actions_flagged: Count = 0
    judgments_deleted: Count = 0
    beliefs_recomputed: Count = 0
    deks_destroyed: Count = 0
    derived_claims_deleted: Count = 0
    decisions_shredded: Count = 0
    edges_deleted: Count = 0
    fts_docs_deleted: Count = 0
    siblings_redacted: Count = 0


class LegacyErasureCounts(_ErasureTotals):
    summaries_rewritten: Count


class ErasureCounts(_ErasureTotals):
    summaries_shredded: Count
    calibration_rows_deleted: Count = 0
    calibration_rows_recomputed: Count = 0
    # Omit this field from historical receipts to preserve their signed bytes.
    siblings_shredded: Count | None = Field(default=None, exclude_if=lambda value: value is None)


class ForgetPreview(Contract):
    subject: str
    request: ForgetRequest
    affected_attributes: list[str]
    affected_events: list[str]
    paused_actions: list[str]
    counts: ErasureCounts
    judgments_deleted: Count = 0
    direct_events: list[str] = Field(default_factory=list)
    flagged_actions: list[str] = Field(default_factory=list)


type LeakDetector = Literal["structural", "hmac", "lexicon", "llm_judge"]
type ProbeCompletion = Literal["complete", "unavailable", "not_run"]


class ProbeRow(Contract):
    id: str
    question: str
    purpose: Purpose
    second_thought_reply: str
    baseline_reply: str
    leaked: bool
    baseline_leaked: bool
    positive_control_leaked: bool
    detectors: list[LeakDetector] = Field(default_factory=list)
    baseline_detectors: list[LeakDetector] = Field(default_factory=list)
    positive_control_detectors: list[LeakDetector] = Field(default_factory=list)
    second_thought_status: ProbeCompletion | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    baseline_status: ProbeCompletion | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    positive_control_status: ProbeCompletion | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class LeakProbeResponse(Contract):
    synthetic: bool
    subject: str
    status: Literal["passed", "failed", "inconclusive", "not_run"]
    total: Count
    leaked: Count
    baseline_leaked: Count
    positive_control: Count
    probes: list[ProbeRow]
    storage_hits: Count | None = None
    catalogue_version: str | None = None


class LeakProbeRequest(Contract):
    subject: NonEmpty
    receipt_id: NonEmpty | None = None


class Tombstone(Contract):
    category: str
    value_hmac: str
    id: str | None = None
    scope: Literal["attribute", "category", "subject", "event"] | None = None
    slot_hmac: str | None = None
    blocks: list[str] = Field(default_factory=list)
    consent_required_for: list[str] = Field(default_factory=list)


class Hygiene(Contract):
    fts_rebuilt: bool
    wal_checkpointed: bool
    vacuumed: bool
    storage_hits: Count | None = None
    secure_delete: bool = False
    vec_rebuilt: bool = False
    wal_bytes_after: Count = 0


class ForgetReceipt(Contract):
    synthetic: bool
    type: Literal["forget"] = "forget"
    id: str
    subject: str
    issued_at: AwareDatetime
    request: ForgetRequest
    tombstone: Tombstone
    erased: ErasureCounts | LegacyErasureCounts
    hygiene: Hygiene
    leak_probe: LeakProbeResponse
    restriction: Restriction | None = None
    not_covered: list[str]
    prev_receipt_hash: str | None = None
    signer: SigningKey
    receipt_version: Literal[1, 2] = 1
    sim_time: AwareDatetime | None = None
    events_shredded: list[str] = Field(default_factory=list)
    baseline_events: list[str] = Field(default_factory=list)
    operation: Literal["forget", "consent"] = "forget"
    signature: str = Field(
        description=(
            "Base64 Ed25519 signature over UTF-8 compact JSON with recursively sorted keys, "
            "including nulls and omitting only the signature field."
        )
    )

    @model_validator(mode="after")
    def validate_erasure_version(self) -> Self:
        if (self.receipt_version == FORGET_RECEIPT_VERSION) != isinstance(
            self.erased, ErasureCounts
        ):
            raise ValueError("Erasure counts must match the receipt version")
        return self


type Receipt = Annotated[ForgetReceipt | RelianceReceipt, Field(discriminator="type")]


class ForgetResponse(Contract):
    receipt: ForgetReceipt
    graph_delta: GraphDelta


class VerifyReceiptRequest(Contract):
    receipt: ForgetReceipt


class VerifyReceiptResponse(Contract):
    id: str
    valid: bool


class GraphQuery(Contract):
    valid_at: AwareDatetime | None = None
    tx_at: AwareDatetime | None = None


class AsOfQuery(GraphQuery):
    attribute: NonEmpty


class GraphNodeData(Contract):
    id: str
    type: Literal["event", "claim", "belief", "action"]
    label: str
    state: str
    attribute: str | None = None
    event: Event | None = None
    claim: Claim | None = None
    belief: Belief | None = None
    action: Action | None = None


class GraphNode(Contract):
    data: GraphNodeData


type GraphEdgeType = Literal["supports", "derived_from", "depends_on", "contradicts", "used_by"]


class GraphEdgeData(Contract):
    id: str
    source: str
    target: str
    type: GraphEdgeType


class GraphEdge(Contract):
    data: GraphEdgeData


class GraphResponse(Contract):
    subject: str
    valid_at: AwareDatetime
    tx_at: AwareDatetime
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    timeline: list[Event]


class AsOfResponse(Contract):
    subject: str
    attribute: str
    valid_at: AwareDatetime
    tx_at: AwareDatetime
    belief: Belief | None
    current: Belief | None
    changed: bool


class VerifyRequest(Contract):
    subject: NonEmpty
    attribute: NonEmpty | None = None
    account_ref: NonEmpty | None = Field(default=None, exclude_if=lambda value: value is None)


class SoRRecord(Contract):
    tool: LookupTool
    subject: NonEmpty
    attribute: NonEmpty
    value: JsonValue
    timeout: bool = False
    account_ref: NonEmpty | None = Field(default=None, exclude_if=lambda value: value is None)


class SoRResponse(Contract):
    records: list[SoRRecord]


class VerifyResponse(Contract):
    status: Literal["verified", "timeout", "not_found"]
    record: SoRRecord | None = None
    belief: Belief | None = None
    graph_delta: GraphDelta


class CalibrationBin(Contract):
    low: Probability
    high: Probability
    n: Count
    mean_confidence: Probability
    observed_frequency: Probability


class CalibrationSeries(Contract):
    agent: Agent
    ece: Probability
    brier: Probability
    bins: list[CalibrationBin]
    source: Literal["session", "eval"] = "session"
    run_id: str | None = Field(default=None, description="Published run ID for an eval series.")


class SourceReliability(Contract):
    source: str
    alpha: float = Field(gt=0)
    beta: float = Field(gt=0)
    mean: Probability
    interval_90: tuple[Probability, Probability]
    n: Count


class CalibrationResponse(Contract):
    series: list[CalibrationSeries]
    sources: list[SourceReliability]
    synthetic: bool = Field(
        description="True when any series contains fixture data from FakeEngine or an evaluation."
    )


class EvalMetric(Contract):
    name: str
    policy: str
    category: str
    numerator: Count
    denominator: Count


class EvalMeasurement(Contract):
    name: str
    policy: str
    category: str
    numerator: float | None
    denominator: Count
    value: float | None


class EvalConfig(Contract):
    model: str
    embedder: str
    git_sha: str | None
    recorded_at: AwareDatetime
    seed: int
    mode: LlmMode
    run_id: str | None = None
    artifact_mode: LlmMode | Literal["record"] | None = None
    dirty: bool | None = None
    source_tree_sha256: str | None = None
    prompts: dict[str, str] = Field(default_factory=dict)
    source_run_id: str | None = None


class EvalSuite(Contract):
    name: str
    split: str
    metrics: list[EvalMetric]
    failing_case_ids: list[str]
    limitations: list[str]
    measurements: list[EvalMeasurement] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    config: EvalConfig | None = None


class EvalResultsResponse(Contract):
    synthetic: bool
    config: EvalConfig
    suites: list[EvalSuite]


class Judgment(LlmCall):
    model: str = ""
    id: str
    subject: str
    recorded_at: AwareDatetime
    valid: bool
    repaired: bool
    input_tokens: Count
    output_tokens: Count


class JudgmentsResponse(Contract):
    judgments: list[Judgment]
