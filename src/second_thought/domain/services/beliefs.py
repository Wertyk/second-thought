"""Pure projection of independent evidence within a single belief slot."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from math import exp2, fsum, prod
from typing import Literal

from second_thought.domain.model.registry import AttributeSpec, Registry, SourceSpec
from second_thought.domain.services.provenance import ClaimOrigin

type State = Literal["REVOKED", "SUPERSEDED", "STALE", "CONTESTED", "KNOWN", "LIKELY", "UNSURE"]
type Lane = tuple[bytes, str, Literal[-1, 1]]
_MAX_CREDIBILITY = 0.95
_CONFLICT_WEIGHT = 0.5
_CONTEST_MASS = 0.2
_KNOWN_P, _KNOWN_U = 0.85, 0.2
_LIKELY_P, _LIKELY_U = 0.6, 0.5
_VACUOUS_PRIOR = SourceSpec(1, 1)


@dataclass(frozen=True, slots=True)
class Invalidation:
    observed_at: datetime
    reason: str
    event_id: str | None
    dependent_claims: frozenset[str] = frozenset()
    prior_claims_at_same_time: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Evidence:
    claim: ClaimOrigin
    mass: float


@dataclass(frozen=True, slots=True)
class Candidate:
    key: bytes
    b: float
    d: float
    u: float
    a: float
    p: float
    positive: float
    negative: float
    state: State
    mentions: int
    roots: tuple[Evidence, ...]
    opposing_roots: tuple[Evidence, ...]
    freshest: datetime
    valid_from: datetime | None
    valid_to: datetime | None
    announced: bool
    invalidation: Invalidation | None


@dataclass(frozen=True, slots=True)
class SlotProjection:
    candidates: tuple[Candidate, ...]
    conflicts: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class _Report:
    claim: ClaimOrigin
    credibility: float
    position: int

    @property
    def observed(self) -> datetime:
        return self.claim.provenance.observed_at

    @property
    def start(self) -> datetime:
        return self.claim.valid_from or self.observed

    @property
    def plan(self) -> bool:
        return self.claim.provenance.basis == "intent" or self.start > self.observed

    @property
    def lane(self) -> Lane:
        return (
            self.claim.slot.value_key,
            self.claim.provenance.root_id,
            self.claim.slot.polarity,
        )


def source_opinion(prior: SourceSpec) -> tuple[float, float, float]:
    """With prior weight two, Beta(alpha, beta) maps to (alpha-1, beta-1, 2) / (alpha+beta)."""
    total = prior.alpha + prior.beta
    return (prior.alpha - 1) / total, (prior.beta - 1) / total, 2 / total


def _discount(claim: ClaimOrigin, registry: Registry, spec: AttributeSpec) -> float:
    """Multiply source belief by each relay, the inference rule once, and the hedge.

    The resulting credibility supports the assertion or denial according to its
    polarity. Lost credibility contributes no evidence to the opposing side.
    """
    provenance = claim.provenance
    rule = spec.inference.rule_reliability or "inference_rule"
    relays = provenance.relay_chain
    if provenance.basis == "inferred":
        # S1 stores an inference marker in the chain, including for inherited inferences.
        relays = (*relays[:-1], rule) if relays[-1:] == ("inference_rule",) else (*relays, rule)
    factors = (
        source_opinion(registry.sources.get(source, _VACUOUS_PRIOR))[0]
        for source in (provenance.source_type, *relays)
    )
    return min(_MAX_CREDIBILITY, prod(factors) * registry.parameters.hedges[claim.hedge])


def _evidence(credibility: float, w: float) -> float:
    """Convert one-sided belief x to evidence W·x/(1-x) for either polarity."""
    return w * credibility / (1 - credibility)


def age_days(then: datetime, now: datetime) -> float:
    return max(0.0, (now - then).total_seconds() / 86400)


def _decay(then: datetime, now: datetime, spec: AttributeSpec) -> float:
    """Time contributes decay = 2^(-age/half-life); a timeless slot has decay = 1."""
    if spec.half_life_days is None:
        return 1.0
    return exp2(-age_days(then, now) / spec.half_life_days)


def _ramp(report: _Report, now: datetime) -> float:
    """An announcement ramps from zero to one over its effective date interval."""
    end = report.claim.valid_from_hi or report.start
    if now < report.start:
        return 0.0
    if now >= end:
        return 1.0
    return (now - report.start) / (end - report.start)


def _overlap(first: _Report, second: _Report) -> bool:
    return all(
        end is None or max(first.start, second.start) < end
        for end in (first.claim.valid_to, second.claim.valid_to)
    )


def _rivals(report: _Report, reports: Sequence[_Report]) -> list[_Report]:
    # Reports are unique by root, value and observation. Copies cannot compound succession or plan.
    return [
        newer
        for newer in reports
        if newer.claim.slot.polarity == 1
        and newer.lane[0] != report.lane[0]
        and (newer.observed, newer.position) > (report.observed, report.position)
        and (newer.plan or _overlap(report, newer))
    ]


def _succession(
    report: _Report, rivals: Sequence[_Report], resolutions: frozenset[str]
) -> datetime | None:
    return min(
        (
            newer.start
            for newer in rivals
            if not newer.plan
            and (newer.lane[1] == report.lane[1] or newer.claim.claim_id in resolutions)
        ),
        default=None,
    )


@dataclass(frozen=True, slots=True)
class _WeightedReport:
    report: _Report
    competitors: tuple[_Report, ...]
    end: datetime | None
    invalidation: Invalidation | None
    base_mass: float

    def mass(self, now: datetime, spec: AttributeSpec) -> float:
        """Multiply evidence by decay, succession, plan and invalidation.

        Supersession discounts by (1-credibility) per newer rival report, or zero
        for same-root succession. The fixed prefix retains those discounts when
        a rival expires. Plans only attenuate existing evidence. The stale factor
        is included in base_mass when an uncleared invalidation postdates a claim.
        """
        if (
            self.report.plan
            or (self.end is not None and now >= self.end)
            or (
                self.invalidation is not None
                and self.report.claim.claim_id in self.invalidation.dependent_claims
            )
        ):
            return 0.0
        plan_discount = prod(
            1 - plan.credibility * _ramp(plan, now) for plan in self.competitors if plan.plan
        )
        return self.base_mass * _decay(self.report.observed, now, spec) * plan_discount


def _weight(  # noqa: PLR0913
    report: _Report,
    reports: Sequence[_Report],
    invalidation: Invalidation | None,
    registry: Registry,
    spec: AttributeSpec,
    *,
    resolutions: frozenset[str],
) -> _WeightedReport:
    rivals = _rivals(report, reports) if spec.mutable and spec.cardinality == "functional" else []
    ends = [
        date
        for date in (report.claim.valid_to, _succession(report, rivals, resolutions))
        if date is not None
    ]
    stale = (
        invalidation
        if invalidation
        and (
            invalidation.observed_at > report.observed
            or report.claim.claim_id in invalidation.dependent_claims
            or report.claim.claim_id in invalidation.prior_claims_at_same_time
        )
        else None
    )
    newer_discount = prod(
        1 - rival.credibility
        for rival in rivals
        if not rival.plan and rival.lane[1] != report.lane[1]
    )
    base = _evidence(report.credibility, registry.parameters.w) * newer_discount
    return _WeightedReport(
        report,
        tuple(rivals),
        min(ends, default=None),
        stale,
        base * (registry.parameters.stale_factor if stale else 1),
    )


def _cap(report: _Report, registry: Registry, spec: AttributeSpec) -> float:
    limit = spec.provenance_caps.get(report.claim.provenance.root_kind, 1.0)
    return _evidence(limit, registry.parameters.w) if limit < 1 else float("inf")


def _fuse(
    reports: Sequence[_WeightedReport],
    registry: Registry,
    spec: AttributeSpec,
    now: datetime,
) -> dict[Lane, Evidence]:
    """Take the maximum discounted mass within each root and cap its contribution.

    The opinion step sums contributions across independent roots. Ties prefer
    the originating report so a copy cannot replace its provenance metadata.
    """
    lanes: dict[Lane, Evidence] = {}
    for weighted in reports:
        report = weighted.report
        mass = min(weighted.mass(now, spec), _cap(report, registry, spec))
        best = lanes.get(report.lane)
        if best is None or mass > best.mass:
            lanes[report.lane] = Evidence(report.claim, mass)
    return lanes


def _conflicts(reports: Sequence[_Report], spec: AttributeSpec) -> tuple[tuple[str, str], ...]:
    """Find incompatible overlapping assertions from distinct credible roots."""
    strong = [
        report
        for report in reports
        if report.lane[2] == 1
        and not report.plan
        and min(report.credibility, spec.provenance_caps.get(report.claim.provenance.root_kind, 1))
        >= _CONFLICT_WEIGHT
    ]
    return tuple(
        (left.claim.claim_id, right.claim.claim_id)
        for left, right in combinations(strong, 2)
        if left.lane[0] != right.lane[0] and left.lane[1] != right.lane[1] and _overlap(left, right)
    )


def _state(  # noqa: PLR0911, PLR0913
    *, revoked: bool, superseded: bool, stale: bool, contested: bool, p: float, u: float
) -> State:
    """Apply state precedence before testing the KNOWN and LIKELY thresholds."""
    if revoked:
        return "REVOKED"
    if superseded:
        return "SUPERSEDED"
    if stale:
        return "STALE"
    if contested:
        return "CONTESTED"
    if p >= _KNOWN_P and u <= _KNOWN_U:
        return "KNOWN"
    if p >= _LIKELY_P and u <= _LIKELY_U:
        return "LIKELY"
    return "UNSURE"


def _distinct_reports(
    claims: Sequence[ClaimOrigin], registry: Registry, spec: AttributeSpec
) -> list[_Report]:
    by_id = {claim.claim_id: claim for claim in claims}
    reports: dict[
        tuple[Lane, datetime, bool, datetime | None, datetime | None, datetime | None], _Report
    ] = {}
    for position, claim in enumerate(claims):
        parent = by_id.get(claim.provenance.parent_claim_id or "")
        if parent is not None and parent.slot == claim.slot:
            # S1 gives a linked copy the original observation and validity.
            continue
        if (
            claim.provenance.parent_claim_id is not None
            and parent is None
            and claim.provenance.basis != "inferred"
        ):
            continue
        report = _Report(claim, _discount(claim, registry, spec), position)
        key = (
            report.lane,
            report.observed,
            report.plan,
            claim.valid_from,
            claim.valid_from_hi,
            claim.valid_to,
        )
        incumbent = reports.get(key)
        if incumbent is None or report.credibility > incumbent.credibility:
            reports[key] = report
    return list(reports.values())


def _opinion_lanes(
    weighted: Sequence[_WeightedReport], registry: Registry, spec: AttributeSpec, now: datetime
) -> tuple[dict[Lane, Evidence], dict[Lane, Evidence], dict[bytes, float]]:
    """Fuse masses and keep normalization monotone for competing evidence.

    A changing plan, an expiring report or a binding cap can otherwise make a
    rival's normalized b grow while all raw masses fall. Anchor rivalled lanes
    to their capped masses at the latest observation and age that budget at a
    common rate. Selective losses go to OTHER, so they cannot make rivals stronger.
    One-sided opinions use the exact capped, discounted mass at the requested time.
    """
    current = _fuse(weighted, registry, spec, now)
    if not weighted:
        return current, {}, {}
    anchor = max(row.report.observed for row in weighted)
    reference = _fuse(weighted, registry, spec, anchor)
    lanes_by_opinion: dict[bytes, set[tuple[bytes, int]]] = defaultdict(set)
    for (key, _, polarity), evidence in reference.items():
        if evidence.mass:
            group = b"" if spec.cardinality == "functional" else key
            lanes_by_opinion[group].add((key, polarity))
    reserves: dict[bytes, float] = defaultdict(float)
    decay = _decay(anchor, now, spec)
    for lane, evidence in current.items():
        group = b"" if spec.cardinality == "functional" else lane[0]
        if len(lanes_by_opinion[group]) <= 1:
            continue
        budget = reference[lane].mass * decay
        mass = min(evidence.mass, budget)
        current[lane] = Evidence(evidence.claim, mass)
        reserves[group] += budget - mass
    return current, reference, reserves


def _contested_keys(
    reference: Mapping[Lane, Evidence],
    conflicts: Sequence[tuple[str, str]],
    weighted: Sequence[_WeightedReport],
    spec: AttributeSpec,
    w: float,
) -> set[bytes]:
    """Keep conflicts and comparable disjoint evidence contested in a fixed prefix."""
    anchor = max(row.report.observed for row in weighted)
    live_claims = {
        row.report.claim.claim_id: row.report.lane[0]
        for row in weighted
        if row.end is None or row.end > anchor
    }
    explicit = {
        live_claims[claim_id]
        for pair in conflicts
        if all(claim_id in live_claims for claim_id in pair)
        for claim_id in pair
    }
    positive: dict[bytes, float] = defaultdict(float)
    negative: dict[bytes, float] = defaultdict(float)
    roots: dict[bytes, set[str]] = defaultdict(set)
    for (key, root, polarity), evidence in reference.items():
        if evidence.mass:
            (positive if polarity == 1 else negative)[key] += evidence.mass
            if polarity == 1:
                roots[key].add(root)
    if spec.cardinality == "multi":
        return {
            key
            for key in positive
            if min(positive[key], negative[key])
            >= _CONTEST_MASS * (positive[key] + negative[key] + w)
        }
    ranked = sorted(positive, key=lambda key: (-positive[key], key))
    if ranked[1:]:
        first, second = ranked[:2]
        threshold = _CONTEST_MASS * (fsum(positive.values()) + fsum(negative.values()) + w)
        if positive[second] >= max(threshold, 0.5 * positive[first]) and roots[first].isdisjoint(
            roots[second]
        ):
            explicit.update((first, second))
    return explicit


@dataclass(frozen=True, slots=True)
class _Opinion:
    b: float
    d: float
    u: float
    a: float
    p: float


def _opinion(positive: float, other: float, w: float, base_rate: float) -> _Opinion:
    """Normalize evidence with prior weight W and project probability P = b + a·u.

    Functional slots share a multinomial denominator; denials, rivals and
    reserved mass belong to the complement. Multi-valued slots normalize each
    value independently, using that value's denials as negative evidence.
    """
    total = positive + other + w
    b, d, u = positive / total, other / total, w / total
    return _Opinion(b, d, u, base_rate, b + base_rate * u)


def project_slot(  # noqa: PLR0913
    claims: Sequence[ClaimOrigin],
    registry: Registry,
    spec: AttributeSpec,
    *,
    now: datetime,
    base_rates: Mapping[bytes, float],
    invalidations: Mapping[bytes | None, Invalidation],
    revoked: frozenset[bytes] = frozenset(),
    resolutions: frozenset[str] = frozenset(),
    announced_changes: frozenset[str] = frozenset(),
    action_derived: frozenset[str] = frozenset(),
) -> SlotProjection:
    """Project one subject/scope/attribute using only observations visible at valid time."""
    visible = [claim for claim in claims if claim.provenance.observed_at <= now]
    reports = _distinct_reports(visible, registry, spec)
    weighted = [
        _weight(
            report,
            reports,
            max(
                (
                    row
                    for key in (None, report.lane[0])
                    if (row := invalidations.get(key)) is not None
                ),
                key=lambda row: row.observed_at,
                default=None,
            ),
            registry,
            spec,
            resolutions=resolutions,
        )
        for report in reports
        if report.lane[0] not in revoked
    ]
    active_reports = [row.report for row in weighted]
    conflicts = _conflicts(active_reports, spec) if spec.cardinality == "functional" else ()
    current, reference, reserves = _opinion_lanes(weighted, registry, spec, now)
    contests = (
        _contested_keys(reference, conflicts, weighted, spec, registry.parameters.w)
        if weighted
        else set()
    )
    support: dict[bytes, list[Evidence]] = defaultdict(list)
    opposition: dict[bytes, list[Evidence]] = defaultdict(list)
    for (key, _, polarity), evidence in sorted(current.items()):
        if evidence.mass:
            (support if polarity == 1 else opposition)[key].append(evidence)
    grouped: dict[bytes, list[_WeightedReport]] = defaultdict(list)
    for row in weighted:
        grouped[row.report.lane[0]].append(row)
    announcement = max(
        (
            claim.provenance.observed_at
            for claim in visible
            if claim.claim_id in announced_changes
            and claim.slot.polarity == 1
            and claim.slot.value_key in grouped
            and all(row.report.plan for row in grouped[claim.slot.value_key])
        ),
        default=None,
    )
    visible_by_value: dict[bytes, list[ClaimOrigin]] = defaultdict(list)
    for claim in visible:
        visible_by_value[claim.slot.value_key].append(claim)
    candidates = []
    for key, mentions in sorted(visible_by_value.items()):
        if key not in grouped and key not in revoked:
            continue
        rivals = spec.cardinality == "functional"
        positive = fsum(evidence.mass for evidence in support[key])
        negative = fsum(evidence.mass for evidence in opposition[key])
        other = fsum(
            evidence.mass
            for lane, evidence in current.items()
            if (rivals or lane[0] == key) and (lane[0] != key or lane[2] == -1)
        ) + reserves.get(b"" if rivals else key, 0.0)
        fallback_rate = 1 / (len(visible_by_value) + 1) if rivals else 0.5
        opinion = _opinion(
            positive, other, registry.parameters.w, base_rates.get(key, fallback_rate)
        )
        candidates.append(
            _candidate(
                key,
                grouped[key],
                mentions,
                opinion,
                roots=tuple(support[key]),
                opposing=tuple(opposition[key]),
                spec=spec,
                now=now,
                positive=positive,
                negative=negative,
                contested=key in contests,
                revoked=key in revoked,
                announcement=announcement,
                action_derived=action_derived,
            )
        )
    return SlotProjection(tuple(candidates), conflicts)


def _candidate(  # noqa: PLR0913
    key: bytes,
    rows: Sequence[_WeightedReport],
    mentions: Sequence[ClaimOrigin],
    opinion: _Opinion,
    *,
    roots: tuple[Evidence, ...],
    opposing: tuple[Evidence, ...],
    spec: AttributeSpec,
    now: datetime,
    positive: float,
    negative: float,
    contested: bool,
    revoked: bool,
    announcement: datetime | None,
    action_derived: frozenset[str],
) -> Candidate:
    factual = [row for row in rows if not row.report.plan]
    supporting = [row for row in factual if row.report.lane[2] == 1] or factual
    fresh_rows = (
        [row for row in supporting if row.end is None or row.end > now] or supporting or list(rows)
    )
    freshest = max(
        (row.report.observed for row in fresh_rows),
        default=max(claim.provenance.observed_at for claim in mentions),
    )
    invalidation = (
        max(
            (row.invalidation for row in fresh_rows if row.invalidation is not None),
            key=lambda row: row.observed_at,
            default=None,
        )
        if all(row.invalidation is not None for row in fresh_rows)
        else None
    )
    ended = bool(supporting) and all(row.end is not None and row.end <= now for row in supporting)
    aged = (
        spec.half_life_days is not None
        and age_days(freshest, now) > spec.stale_after_half_lives * spec.half_life_days
    )
    announced = bool(rows) and not factual
    competes = (
        announcement is not None
        and not announced
        and not any(
            root.claim.provenance.observed_at > announcement
            and root.claim.claim_id not in action_derived
            for root in roots
        )
    )
    state = _state(
        revoked=revoked,
        superseded=ended,
        stale=invalidation is not None or aged,
        contested=contested or competes,
        p=opinion.p,
        u=opinion.u,
    )
    return Candidate(
        key,
        opinion.b,
        opinion.d,
        opinion.u,
        opinion.a,
        opinion.p,
        positive,
        negative,
        state,
        len(mentions),
        roots,
        opposing,
        freshest,
        min((row.report.start for row in fresh_rows), default=None),
        max((row.end for row in supporting if row.end is not None), default=None)
        if ended
        else None,
        announced,
        invalidation,
    )
