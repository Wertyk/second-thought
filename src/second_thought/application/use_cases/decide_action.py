"""Apply the stakes gate to purpose-scoped beliefs and simulated outcomes."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime

from pydantic import JsonValue

from second_thought.application import dto
from second_thought.application.ports.turns import RecordSimulator, RecordSnapshot
from second_thought.domain.model.registry import ActionSpec, Registry, ScopeKind
from second_thought.domain.services.beliefs import source_opinion
from second_thought.domain.services.scopes import scope_matches
from second_thought.domain.services.stakes import (
    UNKNOWN,
    Confidence,
    branch_outcomes,
    passes,
    verification_options,
)

_INACTIVE = {dto.BeliefState.REVOKED, dto.BeliefState.SUPERSEDED}
_DISPUTED = {dto.BeliefState.STALE, dto.BeliefState.CONTESTED}
_REFUND = "refund.instant_no_photo"
_STANDARD = "refund.standard"
_COVERED_PROBABILITY = 0.9
_HIGH_UNCERTAINTY = 0.5
ACTION_SCOPE_KINDS: tuple[ScopeKind, ...] = ("household", "account")


@dataclass(frozen=True, slots=True)
class GateRequest:
    action: str
    purpose: dto.Purpose | None
    candidates: Mapping[str, Sequence[dto.ReliedOn]]
    scope: str
    now: datetime
    order_age: int | None = None
    blocked: Mapping[str, str] = field(default_factory=dict)
    since: Mapping[str, datetime] = field(default_factory=dict)
    baseline: bool = False
    scope_refs: Mapping[ScopeKind, str | None] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class GateResult:
    decision: dto.Decision
    verification: dto.VerificationChoice
    branches: list[dto.Branch] = field(default_factory=list)
    invariant: bool = False
    outcome: str = UNKNOWN
    lookup_attribute: str | None = None
    evaluated: Mapping[str, tuple[str, ActionSpec]] = field(default_factory=dict)
    scope_required: ScopeKind | None = None

    def requirement_for(self, row: dto.ReliedOn) -> dto.GateRequirement | None:
        rule = self.evaluated.get(row.attribute)
        if rule is None:
            return None
        action, spec = rule
        return dto.GateRequirement(
            action=action,
            p_min=spec.p_min,
            max_u=None if spec.max_u == 1 else spec.max_u,
            forbidden_states=[dto.BeliefState(state) for state in spec.forbid_states],
            required_root_kinds=list(spec.require_root_kinds),
            met=passes(spec, _confidence(row)),
        )


def _confidence(row: dto.ReliedOn) -> Confidence:
    return Confidence(row.p, row.u, row.state, frozenset(root.kind for root in row.roots))


def active[T: dto.ReliedOn](rows: Sequence[T]) -> list[T]:
    return [row for row in rows if row.state not in _INACTIVE]


def factual(rows: Sequence[dto.ReliedOn]) -> list[dto.ReliedOn]:
    return [row for row in active(rows) if all(flag.code != "announced" for flag in row.flags)]


def account_ref(rows: Sequence[dto.ReliedOn], refs: Mapping[ScopeKind, str | None]) -> str | None:
    if "account" in refs:
        return refs["account"]
    return next((row.scope_ref for row in active(rows) if row.scope_kind == "account"), None)


def lookup_snapshot(
    simulator: RecordSimulator, tool: dto.LookupTool, request: dto.VerifyRequest, now: datetime
) -> RecordSnapshot | None:
    if request.account_ref is None:
        return simulator.lookup(tool, request.subject, request.attribute, now)
    if tool != dto.LookupTool.LOYALTY:
        return None
    return next(
        (
            snapshot
            for snapshot in reversed(simulator.list())
            if snapshot.record.tool == tool
            and snapshot.record.subject == request.subject
            and snapshot.record.account_ref == request.account_ref
            and (request.attribute is None or snapshot.record.attribute == request.attribute)
            and snapshot.observed_at <= now
            and snapshot.effective_at <= now
        ),
        None,
    )


def _evaluate(outcome: str, assignment: Mapping[str, JsonValue], order_age: int | None) -> str:
    if outcome == "compare_order_age_to_return_window":
        days = assignment.get("return_window_days")
        if type(days) is int and order_age is not None:
            return "approve_return" if order_age <= days else "decline_return"
        return UNKNOWN
    if outcome == "instant_refund_for_gold":
        tier = assignment.get("loyalty_tier")
        if isinstance(tier, str):
            return _REFUND if tier.casefold() == "gold" else _STANDARD
        return UNKNOWN
    if any(value is None for value in assignment.values()):
        return UNKNOWN
    # Distinct action parameters can ship to different addresses or accounts.
    return (
        f"{outcome}: {', '.join(str(value) for value in assignment.values())}"
        if assignment
        else outcome
    )


class DecideAction:
    def __init__(self, registry: Registry, simulator: RecordSimulator) -> None:
        self._registry = registry
        self._simulator = simulator

    def effective_purpose(self, action: str | None, purpose: dto.Purpose | None) -> dto.Purpose:
        if purpose is not None:
            return purpose
        if action is None:
            return dto.Purpose.SUPPORT
        return dto.Purpose(self._registry.actions[action].purpose)

    def purpose_allowed(self, action: str, purpose: dto.Purpose) -> bool:
        spec = self._registry.actions[action]
        return purpose == spec.purpose and all(
            purpose in self._registry.attributes[slot].allowed_purposes for slot in spec.slots
        )

    def run(self, request: GateRequest) -> GateResult:
        spec = self._registry.actions[request.action]
        if not self.purpose_allowed(
            request.action, self.effective_purpose(request.action, request.purpose)
        ):
            return _result(request.action, dto.DecisionKind.REFUSE_PURPOSE, "purpose_not_allowed")

        if request.baseline:
            spec = replace(spec, require_root_kinds=())
        scoped, missing = self.select_scope(
            request.action, request.scope, request.candidates, request.scope_refs
        )
        if missing is not None:
            return self.clarify_scope(request.action, missing)
        return replace(
            self._decide(replace(request, candidates=scoped), spec),
            evaluated={slot: (request.action, spec) for slot in spec.slots},
        )

    def select_scope[T: dto.ReliedOn](
        self,
        action: str,
        subject: str,
        candidates: Mapping[str, Sequence[T]],
        refs: Mapping[ScopeKind, str | None],
    ) -> tuple[dict[str, list[T]], ScopeKind | None]:
        selected = {slot: list(rows) for slot, rows in candidates.items()}
        for slot in self._registry.actions[action].slots:
            kinds = self._registry.attributes[slot].scope_kinds
            scoped = tuple(kind for kind in ACTION_SCOPE_KINDS if kind in kinds)
            if not scoped:
                continue
            rows = selected.get(slot, [])
            resolved: dict[ScopeKind, str | None] = {}
            for kind in scoped:
                ref = refs.get(kind)
                if kind not in refs:
                    available_refs = {
                        row.scope_ref
                        for row in active(rows)
                        if row.scope_kind == kind
                        and (kind == "account" or row.scope_ref is not None)
                    }
                    if len(available_refs) > 1:
                        return {}, kind
                    ref = next(iter(available_refs), None)
                resolved[kind] = ref
            selected[slot] = [
                row
                for row in rows
                if (kind := row.scope_kind) in resolved
                and (
                    row.scope_ref is None
                    if (ref := resolved[kind]) is None
                    else scope_matches(kind, row.scope_ref, subject=subject, requested_ref=ref)
                )
            ]
        return selected, None

    def clarify_scope(self, action: str, kind: ScopeKind) -> GateResult:
        return GateResult(
            dto.Decision(
                kind=dto.DecisionKind.ASK, action=action, reason_code=f"{kind}_scope_required"
            ),
            dto.VerificationChoice(
                chosen="ask_customer",
                cost=self._registry.verifications["ask_customer"].cost,
                rejected=[],
            ),
            scope_required=kind,
        )

    def _decide(self, request: GateRequest, spec: ActionSpec) -> GateResult:
        candidates = {slot: active(request.candidates.get(slot, ())) for slot in spec.slots}
        tops = {
            slot: rows[0] for slot, available in candidates.items() if (rows := factual(available))
        }
        assignment = {slot: row.value for slot, row in tops.items()}

        def evaluate(values: Mapping[str, JsonValue]) -> str:
            return _evaluate(spec.outcome, values, request.order_age)

        outcome = evaluate(assignment)
        if (
            len(tops) == len(spec.slots)
            and outcome != UNKNOWN
            and all(passes(spec, _confidence(row)) for row in tops.values())
        ):
            action = outcome if outcome == _STANDARD else request.action
            if not self.purpose_allowed(action, self.effective_purpose(action, request.purpose)):
                return _result(action, dto.DecisionKind.REFUSE_PURPOSE, "purpose_not_allowed")
            return _result(action, dto.DecisionKind.ACT, "stakes_thresholds_met", outcome=outcome)

        options = {
            slot: self._options(slot, rows, tops.get(slot)) for slot, rows in candidates.items()
        }
        branches = branch_outcomes(options, evaluate)
        rendered = [
            dto.Branch(assignment=values, outcome=result) for values, result in branches.rows
        ]
        same = branches.rows[0][1] if branches.rows else UNKNOWN
        root_needed = frozenset(
            slot
            for slot, row in tops.items()
            if spec.require_root_kinds
            and not any(root.kind in spec.require_root_kinds for root in row.roots)
        )
        if branches.invariant and (not root_needed or same in spec.alternatives):
            action = same if same in spec.alternatives else request.action
            if not self.purpose_allowed(action, self.effective_purpose(action, request.purpose)):
                return _result(action, dto.DecisionKind.REFUSE_PURPOSE, "purpose_not_allowed")
            return _result(
                action,
                dto.DecisionKind.ACT_DESPITE_DOUBT,
                "outcome_invariant",
                branches=rendered,
                invariant=True,
                outcome=same,
            )
        return self._verify(request, spec, branches.discriminating | root_needed, rendered)

    def _options(
        self,
        slot: str,
        rows: Sequence[dto.ReliedOn],
        top: dto.ReliedOn | None,
    ) -> list[JsonValue]:
        domain = self._registry.attributes[slot].domain
        # Expand unrepresented mass into the closed domain's possible values.
        if domain.kind == "closed" and (
            top is None or top.p < _COVERED_PROBABILITY or top.state in _DISPUTED
        ):
            return list(domain.values)
        options = []
        for row in rows:
            if (
                row.p >= self._registry.parameters.epsilon_candidate
                or any(flag.code == "announced" for flag in row.flags)
            ) and row.value not in options:
                options.append(row.value)
        if not options or (
            domain.kind == "open"
            and (
                top is None
                or top.state in _DISPUTED
                or top.u >= _HIGH_UNCERTAINTY
                or sum(b.p for b in rows) < _COVERED_PROBABILITY
            )
        ):
            options.append(None)
        return options

    def _verify(
        self,
        request: GateRequest,
        spec: ActionSpec,
        slots: frozenset[str],
        branches: list[dto.Branch],
    ) -> GateResult:
        def blocked(option: str, resolves: frozenset[str]) -> str | None:
            if option in request.blocked:
                return request.blocked[option]
            if option not in dto.LookupTool:
                return (
                    None
                    if option == "ask_customer"
                    else "Verification is unavailable in this session"
                )
            failures = [
                reason
                for slot in sorted(resolves)
                if (reason := self._lookup_problem(dto.LookupTool(option), request, slot))
                is not None
            ]
            return failures[0] if len(failures) == len(resolves) else None

        weights = {
            source: source_opinion(prior)[0] for source, prior in self._registry.sources.items()
        }
        choice, rejected = verification_options(
            spec,
            self._registry.verifications,
            slots,
            blocked,
            reliability=weights,
        )
        verification = dto.VerificationChoice(
            chosen=choice,
            cost=self._registry.verifications[choice].cost if choice is not None else None,
            rejected=[
                dto.RejectedVerification(option=option, reason=reason)
                for option, reason in rejected.items()
            ],
        )
        if choice is None:
            alternative = next(
                (
                    name
                    for name in spec.alternatives
                    if self.purpose_allowed(name, self.effective_purpose(name, request.purpose))
                    and not self._registry.actions[name].slots
                ),
                None,
            )
            if alternative is not None:
                return _result(
                    alternative,
                    dto.DecisionKind.ACT,
                    "safe_alternative",
                    branches=branches,
                    verification=verification,
                    outcome=alternative,
                )
        kind = (
            dto.DecisionKind.ESCALATE
            if choice is None
            else (dto.DecisionKind.ASK if choice == "ask_customer" else dto.DecisionKind.VERIFY)
        )
        lookup_attribute = None
        if choice is not None and choice in dto.LookupTool:
            rule = self._registry.verifications[choice]
            lookup_attribute = next(
                slot
                for slot in sorted(slots)
                if (rule.resolves == "all" or slot in rule.resolves)
                and self._lookup_problem(dto.LookupTool(choice), request, slot) is None
            )
        return _result(
            request.action,
            kind,
            "verification_required" if choice is not None else "no_discriminating_verification",
            branches=branches,
            verification=verification,
            lookup_attribute=lookup_attribute,
        )

    def _lookup_problem(self, tool: dto.LookupTool, request: GateRequest, slot: str) -> str | None:
        explicit = any(
            request.scope_refs.get(kind) is not None
            for kind in self._registry.attributes[slot].scope_kinds
        )
        scoped_evidence = any(
            row.scope_kind in ACTION_SCOPE_KINDS and row.scope_ref is not None
            for row in active(request.candidates.get(slot, ()))
        )
        if (explicit or scoped_evidence) and tool != dto.LookupTool.LOYALTY:
            return "No lookup is available for the selected scope"
        reference = (
            account_ref(request.candidates.get(slot, ()), request.scope_refs)
            if tool == dto.LookupTool.LOYALTY
            else None
        )
        record = lookup_snapshot(
            self._simulator,
            tool,
            dto.VerifyRequest(subject=request.scope, attribute=slot, account_ref=reference),
            request.now,
        )
        if record is None:
            return (
                "No lookup is available for the selected scope"
                if reference is not None
                else "No record for this slot"
            )
        cause = request.since.get(slot)
        if self._registry.verifications[
            tool
        ].discriminates_if == "record_observed_after_claim" and (
            cause is not None and record.observed_at <= cause
        ):
            return (
                f"CRM record dated {record.observed_at.date()} is not newer than "
                f"the claim dated {cause.date()}"
            )
        return None


def _result(  # noqa: PLR0913
    action: str,
    kind: dto.DecisionKind,
    reason: str,
    *,
    branches: list[dto.Branch] | None = None,
    invariant: bool = False,
    outcome: str = UNKNOWN,
    verification: dto.VerificationChoice | None = None,
    lookup_attribute: str | None = None,
) -> GateResult:
    return GateResult(
        dto.Decision(kind=kind, action=action, reason_code=reason),
        verification or dto.VerificationChoice(chosen=None, cost=None, rejected=[]),
        branches or [],
        invariant,
        outcome,
        lookup_attribute,
    )
