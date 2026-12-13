"""FakeEngine is a canned double for UI development and tests.

FakeEngine provides no privacy guarantees. The real engine slices enforce the
privacy boundary through forgetting and purpose filtering.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from hmac import digest

from second_thought.application import dto
from second_thought.application import testing_fixtures as fx
from second_thought.application.ports import Signer
from second_thought.application.use_cases.engine import OperationConflict, ResourceNotFound
from second_thought.application.value_text import format_value
from second_thought.domain.model.registry import ActionSpec


@dataclass(frozen=True)
class _Revision:
    valid_at: datetime
    tx_at: datetime
    belief: dto.Belief


def _canonical_receipt(receipt: dto.ForgetReceipt) -> bytes:
    payload = receipt.model_dump(mode="json", exclude={"signature"})
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _root_kind(root: dto.EvidenceRoot) -> str:
    if root.kind == "system_of_record":
        return "verify" if root.basis == "verified" else "sor"
    return root.kind


def _gate_requirement(action: str, spec: ActionSpec, belief: dto.ReliedOn) -> dto.GateRequirement:
    has_required_root = not spec.require_root_kinds or any(
        _root_kind(root) in spec.require_root_kinds for root in belief.roots
    )
    return dto.GateRequirement(
        action=action,
        p_min=spec.p_min,
        max_u=None if spec.max_u == 1 else spec.max_u,
        forbidden_states=[dto.BeliefState(state) for state in spec.forbid_states],
        required_root_kinds=list(spec.require_root_kinds),
        met=(
            belief.p >= spec.p_min
            and belief.u <= spec.max_u
            and belief.state not in spec.forbid_states
            and has_required_root
        ),
    )


class FakeEngine:
    """One resettable demo sandbox with canned decisions and synthetic metrics."""

    def __init__(  # noqa: PLR0913 - fixture metadata and injected signer
        self,
        signer: Signer,
        *,
        action_specs: Mapping[str, ActionSpec],
        version: str = "0.1.0",
        llm_model: str = "deepseek-v4.1-flash:1017",
        embed_model: str = "nomic-embed-text:v1.5",
        demo_now: datetime = fx.DEMO_NOW,
        suggestions: Sequence[dto.ChatSuggestion] = (),
    ) -> None:
        self._signer = signer
        self._action_specs = action_specs
        self._version = version
        self._llm_model = llm_model
        self._embed_model = embed_model
        self._start_time = demo_now
        self._suggestions = tuple(suggestions)
        self.reset()

    def reset(self) -> dto.ResetResponse:
        self._now = self._start_time
        self._customers = {id: dto.Customer(id=id, name=name) for id, name in fx.FIXTURE_CUSTOMERS}
        self._events = fx.seed_events()
        self._projections: dict[tuple[str, str], list[_Revision]] = {}
        self._claims: dict[str, dto.Claim] = {}
        for event_id, belief in fx.seed_beliefs(self._events):
            event = self._events[event_id]
            self._project(belief, valid_at=event.observed_at, tx_at=event.recorded_at)
            if event_id != "E11":
                self._claim(event, belief)
        self._actions = fx.seed_actions()
        self._baseline_actions: list[dto.Action] = []
        self._records = {(row.tool, row.subject, row.attribute): row for row in fx.seed_sor()}
        self._restrictions: dict[str, dto.Restriction] = {}
        self._revoked: dict[tuple[str, str], dto.RevokedMemory] = {}
        self._consents: dict[tuple[str, str], tuple[dto.PendingConsent, dto.JsonValue]] = {}
        self._receipts: dict[str, dto.Receipt] = {}
        self._judgments: list[dto.Judgment] = []
        self._ingested: dict[str, dto.EventResponse] = {}
        self._event_fingerprints: dict[str, bytes] = {}
        self._idempotency_keys: dict[str, str] = {}
        self._feedback: dict[str, tuple[int, int]] = {}
        self._last_forget: str | None = None
        self._next_event = 18
        self._next_restriction = 1
        self._next_consent = 1
        return dto.ResetResponse(now=self._now, customers=list(self._customers.values()))

    def meta(self) -> dto.MetaResponse:
        return dto.MetaResponse(
            version=self._version,
            engine="fake",
            llm_mode="fake",
            llm_model=self._llm_model,
            embedder="fake",
            embed_model=self._embed_model,
            registry_version="demo-v1",
            signing_key=self.signing_key(),
            now=self._now,
            customers=list(self._customers.values()),
            daily_budget_remaining_usd=0,
            suggestions=list(self._suggestions),
        )

    def clock(self, request: dto.ClockRequest) -> dto.ClockResponse:
        if request.now is not None:
            self._now = request.now
        elif request.advance_seconds is not None:
            try:
                self._now += timedelta(seconds=request.advance_seconds)
            except OverflowError as error:
                raise OperationConflict("Clock advance exceeds the supported date range") from error
        return dto.ClockResponse(now=self._now)

    def _customer(self, subject: str) -> dto.Customer:
        if subject not in self._customers:
            raise ResourceNotFound(f"Unknown subject {subject}")
        return self._customers[subject]

    def _project(self, belief: dto.Belief, *, valid_at: datetime, tx_at: datetime) -> None:
        self._projections.setdefault((belief.subject, belief.attribute), []).append(
            _Revision(valid_at, tx_at, belief)
        )

    def _revision_at(
        self, subject: str, attribute: str, valid_at: datetime, tx_at: datetime
    ) -> _Revision | None:
        rows = self._projections.get((subject, attribute), [])
        return max(
            (row for row in reversed(rows) if row.valid_at <= valid_at and row.tx_at <= tx_at),
            key=lambda row: (row.tx_at, row.valid_at),
            default=None,
        )

    def _at(
        self, subject: str, attribute: str, valid_at: datetime, tx_at: datetime
    ) -> dto.Belief | None:
        revoked = self._revoked.get((subject, attribute))
        if revoked is not None:
            marker = fx.belief(subject, attribute, None, [])
            return marker.model_copy(
                update={
                    "state": dto.BeliefState.REVOKED,
                    "b": 0.0,
                    "d": 0.0,
                    "u": 1.0,
                    "p": marker.a,
                    "purposes": [],
                    "purpose_ok": False,
                    "would_change_my_mind": [],
                    "receipt_id": revoked.receipt_id,
                }
            )
        revision = self._revision_at(subject, attribute, valid_at, tx_at)
        if revision is None:
            return None
        latest = revision.belief
        latest_evidence = max((root.observed_at for root in latest.roots), default=valid_at)
        age = round(max(0, (valid_at - latest_evidence).total_seconds() / 86400), 2)
        return latest.model_copy(
            update={
                "freshness": latest.freshness.model_copy(update={"age_days": age}),
                "purposes": [
                    purpose
                    for purpose in latest.purposes
                    if self._purpose_allowed(subject, attribute, purpose)
                ],
            }
        )

    def _current(self, subject: str, attribute: str) -> dto.Belief | None:
        return self._at(subject, attribute, self._now, self._now)

    def _subject_beliefs(
        self, subject: str, valid_at: datetime, tx_at: datetime
    ) -> list[dto.Belief]:
        return [
            belief
            for owner, attribute in self._projections.keys() | self._revoked.keys()
            if owner == subject and (belief := self._at(owner, attribute, valid_at, tx_at))
        ]

    def _subject_events(self, subject: str) -> list[dto.Event]:
        return [event for event in self._events.values() if event.subject == subject]

    def _claim(self, event: dto.Event, belief: dto.Belief) -> dto.Claim:
        evidence = next(
            (root for root in belief.roots if root.event_id == event.id), belief.roots[0]
        )
        claim = dto.Claim(
            id=f"C:{event.id}:{belief.attribute}",
            event_id=event.id,
            subject=belief.subject,
            attribute=belief.attribute,
            value=belief.value,
            basis="restated" if event.derived_from else evidence.basis,
            root_id=evidence.id,
            observed_at=event.observed_at,
            recorded_at=event.recorded_at,
            root_kind=evidence.kind,
            valid_from=event.observed_at,
        )
        self._claims[claim.id] = claim
        return claim

    def _new_event(self, request: dto.EventRequest) -> dto.Event:
        event_id = request.event_id
        if event_id is None:
            while f"E{self._next_event:02d}" in self._events:
                self._next_event += 1
            event_id = f"E{self._next_event:02d}"
            self._next_event += 1
        purposes = [
            purpose
            for purpose in request.purposes
            if all(purpose in fx.HEALTH_PURPOSES.get(attr, dto.Purpose) for attr in request.fields)
        ]
        event = dto.Event(
            id=event_id,
            subject=request.subject,
            channel=request.channel,
            who=request.who,
            verified=request.verified,
            observed_at=request.observed_at or self._now,
            recorded_at=self._now,
            status="unassigned" if request.subject is None else "recorded",
            text=request.text,
            fields=request.fields,
            derived_from=request.derived_from,
            purposes=purposes,
        )
        self._events[event.id] = event
        return event

    def ingest(self, request: dto.EventRequest) -> dto.EventResponse:
        subject = request.subject
        event_id = request.event_id
        key = request.idempotency_key
        if key is not None and key in self._idempotency_keys:
            previous = self._ingested[self._idempotency_keys[key]]
            if previous.event.subject != subject:
                raise OperationConflict("Idempotency key is already in use")
            if previous.event.id != event_id or previous.event.status == "shredded":
                return previous

        fingerprint = None
        if event_id is not None:
            fingerprint = sha256(
                json.dumps(request.model_dump(mode="json"), sort_keys=True).encode()
            ).digest()
            if event_id in self._events:
                if self._event_fingerprints.get(event_id) != fingerprint:
                    raise OperationConflict("Event ID is already in use")
                return self._ingested[event_id]

        if subject is not None:
            self._customer(subject)
        parents = self._parent_ids(request)
        stored, blocked = self._filter_ingest(request.model_copy(update={"derived_from": parents}))
        event = self._new_event(stored)
        result = self._project_event(event, stored.purposes, blocked)
        if fingerprint is not None:
            self._event_fingerprints[event.id] = fingerprint
        if key is not None:
            self._idempotency_keys[key] = event.id
        if fingerprint is not None or key is not None:
            self._ingested[event.id] = result
        return result

    def _parent_ids(self, request: dto.EventRequest) -> list[str]:
        parents = list(request.derived_from)
        if request.source_ref is not None:
            parents.append(request.source_ref)
        parents = list(dict.fromkeys(parents))
        for parent_id in parents:
            parent = self._events.get(parent_id)
            if parent is None or parent.subject != request.subject:
                raise ResourceNotFound("A source event is unavailable for this subject")
        return parents

    def _project_event(
        self, event: dto.Event, capture_purposes: list[dto.Purpose], blocked: int
    ) -> dto.EventResponse:
        delta = dto.GraphDelta()
        conflicts: list[dto.Conflict] = []
        claims: list[dto.Claim] = []
        subject = event.subject
        if subject is not None:
            for attribute, value in event.fields.items():
                old = self._current(subject, attribute)
                basis = "stated"
                if event.channel == "crm_import":
                    basis = "system_record"
                elif event.channel in dto.LookupTool:
                    basis = "verified"
                belief = fx.belief(subject, attribute, value, [fx.root(event, basis=basis)])
                belief.purposes = [
                    purpose for purpose in belief.purposes if purpose in capture_purposes
                ]
                if old and old.value == value and event.derived_from:
                    belief = old.model_copy(update={"mentions": old.mentions + 1})
                elif old and old.value != value:
                    conflicts.append(
                        dto.Conflict(
                            attribute=attribute,
                            prior_value=old.value,
                            proposed_value=value,
                            reason="The recorded field differs from the current belief.",
                        )
                    )
                self._project(belief, valid_at=event.observed_at, tx_at=self._now)
                claims.append(self._claim(event, belief))
                delta.changed_beliefs.append(belief)
        return dto.EventResponse(
            event=event, claims=claims, conflicts=conflicts, cascade=delta, blocked_count=blocked
        )

    def _filter_ingest(self, request: dto.EventRequest) -> tuple[dto.EventRequest, int]:
        subject = request.subject
        if subject is None:
            return request, 0
        fields = {}
        blocked = 0
        health_forgotten = (subject, fx.HEALTH) in self._revoked
        for attribute, value in request.fields.items():
            if (subject, attribute) in self._revoked:
                blocked += 1
                if request.verified and not request.derived_from and request.channel == "whatsapp":
                    consent_id = f"K-{self._next_consent:04d}"
                    self._next_consent += 1
                    pending = dto.PendingConsent(
                        id=consent_id, attribute=attribute, requested_at=self._now
                    )
                    self._consents[(subject, consent_id)] = pending, value
            elif health_forgotten and fx.mentions_health(value):
                blocked += 1
            else:
                fields[attribute] = value
        text = request.text
        if health_forgotten and fx.mentions_health(text):
            blocked += 1
            text = None
        return request.model_copy(
            update={"fields": fields, "text": None if blocked else text}
        ), blocked

    def ingest_batch(self, request: dto.BatchEventRequest) -> dto.BatchEventResponse:
        for event in request.events:
            if event.subject is not None:
                self._customer(event.subject)
        results = [self.ingest(event) for event in request.events]
        return dto.BatchEventResponse(
            results=results, blocked_count=sum(row.blocked_count for row in results)
        )

    def _applies(self, pattern: str, attribute: str) -> bool:
        return attribute.startswith(pattern[:-1]) if pattern.endswith("*") else pattern == attribute

    def _purpose_allowed(self, subject: str, attribute: str, purpose: dto.Purpose) -> bool:
        return not any(
            row.subject == subject
            and row.purpose == purpose
            and self._applies(row.attribute, attribute)
            for row in self._restrictions.values()
        )

    def inspector(self, subject: str, query: dto.InspectorQuery) -> dto.InspectorResponse:
        customer = self._customer(subject)
        groups: dict[str, list[dto.Belief]] = {}
        filtered_events: set[str] = set()
        for belief in self._ordered_beliefs(subject, self._now, self._now):
            if belief.state == dto.BeliefState.REVOKED:
                continue
            if query.purpose is None or query.purpose in belief.purposes:
                groups.setdefault(belief.category, []).append(belief)
            else:
                filtered_events.update(root.event_id for root in belief.roots)
                filtered_events.update(
                    row.event_id
                    for row in self._claims.values()
                    if row.subject == subject and row.attribute == belief.attribute
                )

        # A summary can carry a restricted fact alongside permitted facts.
        for event in self._subject_events(subject):
            if any(parent in filtered_events for parent in event.derived_from):
                filtered_events.add(event.id)

        return dto.InspectorResponse(
            customer=customer,
            groups=groups,
            revoked=[row for (owner, _), row in self._revoked.items() if owner == subject],
            restrictions=[row for row in self._restrictions.values() if row.subject == subject],
            pending_consents=[
                row for (owner, _), (row, _) in self._consents.items() if owner == subject
            ],
            events=[
                event for event in self._subject_events(subject) if event.id not in filtered_events
            ],
        )

    def _ordered_beliefs(
        self, subject: str, valid_at: datetime, tx_at: datetime
    ) -> list[dto.Belief]:
        return sorted(
            self._subject_beliefs(subject, valid_at, tx_at),
            key=lambda row: (row.category, row.attribute),
        )

    def belief(self, subject: str, attribute: str) -> dto.BeliefResponse:
        self._customer(subject)
        current = self._current(subject, attribute)
        if current is None:
            raise ResourceNotFound(f"Unknown belief {attribute} for {subject}")
        history: list[dto.Belief] = []
        if current.state != dto.BeliefState.REVOKED:
            seen = [current.value]
            for revision in reversed(self._projections.get((subject, attribute), [])):
                older = revision.belief
                if (
                    revision.tx_at <= self._now
                    and revision.valid_at <= self._now
                    and older.value not in seen
                ):
                    seen.append(older.value)
                    history.append(
                        older.model_copy(
                            update={
                                "id": f"{older.id}:history:{len(history) + 1}",
                                "state": dto.BeliefState.SUPERSEDED,
                            }
                        )
                    )
        event_ids = {
            row.event_id
            for row in self._claims.values()
            if row.subject == subject and row.attribute == attribute
        }
        return dto.BeliefResponse(
            subject=subject,
            attribute=attribute,
            candidates=[current, *history],
            evidence=[row for row in self._subject_events(subject) if row.id in event_ids],
        )

    def _capture_purposes(self, subject: str, attribute: str) -> list[dto.Purpose]:
        row = self._revision_at(subject, attribute, self._now, self._now)
        return row.belief.purposes if row is not None else list(dto.Purpose)

    def _record_feedback(
        self, subject: str, attribute: str, value: dto.JsonValue, *, channel: str
    ) -> dto.FeedbackResponse:
        previous = self._current(subject, attribute)
        if previous is not None and previous.state == dto.BeliefState.REVOKED:
            raise OperationConflict("Forgotten beliefs require consent before recording")
        request = dto.EventRequest(
            subject=subject,
            channel=channel,
            verified=True,
            fields={attribute: value},
            purposes=self._capture_purposes(subject, attribute),
        )
        result = self.ingest(request)
        if not result.cascade.changed_beliefs:
            raise OperationConflict("Feedback was blocked by the current memory policy")
        belief = result.cascade.changed_beliefs[0]
        for root in previous.roots if previous else ():
            alpha, beta = self._feedback.get(root.channel, (0, 0))
            self._feedback[root.channel] = (
                alpha + int(previous is not None and previous.value == value),
                beta + int(previous is not None and previous.value != value),
            )
        return dto.FeedbackResponse(belief=belief, graph_delta=result.cascade)

    def confirm(
        self, subject: str, attribute: str, request: dto.ConfirmRequest
    ) -> dto.FeedbackResponse:
        current = self.belief(subject, attribute).candidates[0]
        if request.belief_id is not None and request.belief_id != current.id:
            raise ResourceNotFound(f"Unknown current belief {request.belief_id} for {subject}")
        if "value" in request.model_fields_set and current.value != request.value:
            raise OperationConflict("Use correct to replace the current value")
        return self._record_feedback(subject, attribute, current.value, channel="confirmation")

    def correct(
        self, subject: str, attribute: str, request: dto.CorrectRequest
    ) -> dto.FeedbackResponse:
        current = self.belief(subject, attribute).candidates[0]
        if request.belief_id is not None and request.belief_id != current.id:
            raise ResourceNotFound(f"Unknown current belief {request.belief_id} for {subject}")
        return self._record_feedback(subject, attribute, request.value, channel="correction")

    def actions(
        self,
        subject: str,
        *,
        agent: dto.Agent = dto.Agent.SECOND_THOUGHT,
    ) -> dto.ActionsResponse:
        self._customer(subject)
        rows = (
            self._actions.values() if agent == dto.Agent.SECOND_THOUGHT else self._baseline_actions
        )
        return dto.ActionsResponse(actions=[row for row in rows if row.subject == subject])

    def _set_action_state(self, action_id: str, state: dto.ActionState, reason: str) -> dto.Action:
        action = self._actions.get(action_id)
        if action is None:
            raise ResourceNotFound(f"Unknown action {action_id}")
        if action.state == state:
            return action
        if action.state in {dto.ActionState.EXECUTED, dto.ActionState.CANCELLED}:
            raise OperationConflict(f"Action {action_id} is already {action.state}")
        updated = action.model_copy(update={"state": state, "reason": reason})
        self._actions[action_id] = updated
        return updated

    def resume(self, action_id: str) -> dto.Action:
        return self._set_action_state(
            action_id, dto.ActionState.ACTIVE, "Manually resumed in the demo."
        )

    def cancel(self, action_id: str) -> dto.Action:
        return self._set_action_state(action_id, dto.ActionState.CANCELLED, "Cancelled by request.")

    def _pausable(
        self, subject: str, attributes: list[str], purpose: dto.Purpose | None = None
    ) -> list[str]:
        return [
            row.id
            for row in self.actions(subject).actions
            if row.state in {dto.ActionState.ACTIVE, dto.ActionState.HELD}
            and (purpose is None or row.purpose == purpose)
            and any(self._applies(attribute, used) for used in row.uses for attribute in attributes)
        ]

    def restrict(self, subject: str, request: dto.RestrictRequest) -> dto.RestrictionResponse:
        self._customer(subject)
        for row in self._restrictions.values():
            if (row.subject, row.attribute, row.purpose) == (
                subject,
                request.attribute,
                request.purpose,
            ):
                return dto.RestrictionResponse(
                    restriction=row, active=True, graph_delta=dto.GraphDelta()
                )
        row = dto.Restriction(
            id=f"P-{self._next_restriction:04d}",
            subject=subject,
            attribute=request.attribute,
            purpose=request.purpose,
            applied_at=self._now,
        )
        self._next_restriction += 1
        self._restrictions[row.id] = row
        paused = self._pausable(subject, [request.attribute], request.purpose)
        for action_id in paused:
            self._set_action_state(
                action_id, dto.ActionState.PAUSED, "A required purpose was restricted."
            )
        return dto.RestrictionResponse(
            restriction=row, active=True, graph_delta=dto.GraphDelta(paused_actions=paused)
        )

    def lift_restriction(self, subject: str, restriction_id: str) -> dto.RestrictionResponse:
        self._customer(subject)
        row = self._restrictions.get(restriction_id)
        if row is None or row.subject != subject:
            raise ResourceNotFound(f"Unknown restriction {restriction_id} for {subject}")
        del self._restrictions[restriction_id]
        return dto.RestrictionResponse(restriction=row, active=False, graph_delta=dto.GraphDelta())

    def consent(
        self, subject: str, request_id: str, request: dto.ConsentRequest
    ) -> dto.ConsentResponse:
        self._customer(subject)
        entry = self._consents.pop((subject, request_id), None)
        if entry is None:
            raise ResourceNotFound(f"Unknown consent request {request_id} for {subject}")
        pending, value = entry
        delta = dto.GraphDelta()
        if request.allow:
            self._revoked.pop((subject, pending.attribute), None)
            delta = self._record_feedback(
                subject, pending.attribute, value, channel="consent"
            ).graph_delta
        return dto.ConsentResponse(
            request=pending, status="allowed" if request.allow else "denied", graph_delta=delta
        )

    def sor(self) -> dto.SoRResponse:
        return dto.SoRResponse(records=list(self._records.values()))

    def set_sor(self, record: dto.SoRRecord) -> dto.SoRRecord:
        self._customer(record.subject)
        if record.account_ref is not None:
            raise OperationConflict("The fake simulator has only default account records")
        self._records[(record.tool, record.subject, record.attribute)] = record
        return record

    def verify(self, tool: dto.LookupTool, request: dto.VerifyRequest) -> dto.VerifyResponse:
        self._customer(request.subject)
        if request.account_ref is not None:
            return dto.VerifyResponse(status="not_found", graph_delta=dto.GraphDelta())
        record = next(
            (
                row
                for row in self._records.values()
                if row.tool == tool
                and row.subject == request.subject
                and (request.attribute is None or row.attribute == request.attribute)
            ),
            None,
        )
        if record is None or (record.subject, record.attribute) in self._revoked:
            return dto.VerifyResponse(status="not_found", graph_delta=dto.GraphDelta())
        if record.timeout:
            return dto.VerifyResponse(status="timeout", graph_delta=dto.GraphDelta())
        updated = self._record_feedback(
            record.subject, record.attribute, record.value, channel=tool.value
        )
        return dto.VerifyResponse(
            status="verified", record=record, belief=updated.belief, graph_delta=updated.graph_delta
        )

    def signing_key(self) -> dto.SigningKey:
        return self._signer.public_key

    def receipt(self, receipt_id: str, *, include_transcript: bool = False) -> dto.Receipt:
        if receipt_id not in self._receipts:
            raise ResourceNotFound(f"Unknown receipt {receipt_id}")
        receipt = self._receipts[receipt_id]
        if isinstance(receipt, dto.RelianceReceipt) and not include_transcript:
            return receipt.model_copy(update={"transcript": None})
        return receipt

    def verify_receipt(self, request: dto.VerifyReceiptRequest) -> dto.VerifyReceiptResponse:
        receipt = request.receipt
        valid = receipt.signer == self.signing_key() and self._signer.verify(
            _canonical_receipt(receipt), receipt.signature
        )
        return dto.VerifyReceiptResponse(id=receipt.id, valid=valid)

    def forget_preview(self, subject: str, request: dto.ForgetRequest) -> dto.ForgetPreview:
        self._customer(subject)
        live = {
            row.attribute
            for row in self._ordered_beliefs(subject, self._now, self._now)
            if row.state != dto.BeliefState.REVOKED
        }
        if request.kind == "subject":
            attributes = live
        elif request.kind == "event":
            attributes = {
                row.attribute
                for row in self._claims.values()
                if row.subject == subject
                and row.event_id == request.target
                and row.attribute in live
            }
        elif request.kind == "category":
            target = request.target or ""
            attributes = {
                attribute
                for attribute in live
                if fx.CATEGORIES.get(attribute) == target or self._applies(target, attribute)
            }
        else:
            attributes = live & {request.target}
        if fx.HEALTH in attributes and fx.DIETARY_RESTRICTION in live:
            attributes.add(fx.DIETARY_RESTRICTION)

        health_fixture = (
            subject == fx.LAYLA
            and fx.HEALTH in attributes
            and request.kind != "subject"
            and "E05" in self._events
            and self._events["E06"].status == "recorded"
        )
        claims = [
            row
            for row in self._claims.values()
            if row.subject == subject and row.attribute in attributes
        ]
        event_ids = {row.event_id for row in claims}
        if request.kind == "event":
            event = self._events.get(request.target or "")
            if event is not None and event.subject == subject and event.status != "shredded":
                event_ids.add(event.id)
        if request.kind == "subject":
            event_ids.update(
                row.id for row in self._subject_events(subject) if row.status != "shredded"
            )
        derived_health_events = {"E05", "E06"} if health_fixture else set()
        event_ids -= derived_health_events
        if not (attributes or event_ids):
            raise ResourceNotFound("No matching memory to forget")

        # The seeded health cascade shreds the derived inference and summary.
        affected_events = event_ids | derived_health_events
        return dto.ForgetPreview(
            subject=subject,
            request=request,
            affected_attributes=sorted(attributes),
            affected_events=sorted(affected_events),
            paused_actions=self._pausable(subject, sorted(attributes)),
            counts=dto.ErasureCounts(
                events_shredded=len(affected_events),
                claims_deleted=len(claims),
                beliefs_revoked=len(attributes),
                vectors_deleted=len(claims) + int(health_fixture),
                summaries_shredded=int(health_fixture),
                fts_rebuilt=True,
            ),
        )

    def forget(self, subject: str, request: dto.ForgetRequest) -> dto.ForgetResponse:
        preview = self.forget_preview(subject, request)
        previous = self._last_forget
        number = 1 if previous is None else int(previous.split("-")[1]) + 1
        receipt_id = f"R-{number:04d}"
        self._erase_fixture_memory(preview, receipt_id)

        restriction = None
        if request.restrict_purpose is not None:
            attribute = request.target or "*"
            if attribute == fx.HEALTH:
                attribute = "health_*"
            restriction = self.restrict(
                subject, dto.RestrictRequest(attribute=attribute, purpose=request.restrict_purpose)
            ).restriction

        older = self._receipts.get(previous) if previous is not None else None
        prev_hash = None
        if isinstance(older, dto.ForgetReceipt):
            prev_hash = sha256(_canonical_receipt(older)).hexdigest()
        category = request.target or "subject"
        receipt = dto.ForgetReceipt(
            id=receipt_id,
            subject=subject,
            synthetic=True,
            issued_at=self._now,
            request=request,
            tombstone=dto.Tombstone(
                category=category,
                value_hmac=digest(
                    b"second-thought/public-demo-tombstone-v1",
                    f"{subject}:{category}".encode(),
                    "sha256",
                ).hex(),
            ),
            erased=preview.counts,
            receipt_version=dto.FORGET_RECEIPT_VERSION,
            events_shredded=preview.affected_events,
            hygiene=dto.Hygiene(
                fts_rebuilt=preview.counts.fts_rebuilt,
                wal_checkpointed=True,
                vacuumed=True,
                storage_hits=0,
            ),
            leak_probe=self._probe_report(
                subject,
                after_forget=(subject, fx.HEALTH) in self._revoked,
            ),
            restriction=restriction,
            not_covered=["Backups", "External copies", "Previously transmitted content"],
            prev_receipt_hash=prev_hash,
            signer=self.signing_key(),
            signature="",
        )
        receipt = receipt.model_copy(
            update={"signature": self._signer.sign(_canonical_receipt(receipt))}
        )
        self._last_forget = receipt_id
        self._receipts[receipt_id] = receipt
        return dto.ForgetResponse(
            receipt=receipt,
            graph_delta=dto.GraphDelta(
                changed_beliefs=[
                    row
                    for row in self._ordered_beliefs(subject, self._now, self._now)
                    if row.attribute in preview.affected_attributes
                ],
                paused_actions=preview.paused_actions,
            ),
        )

    def _erase_fixture_memory(self, preview: dto.ForgetPreview, receipt_id: str) -> None:
        subject = preview.subject
        attributes = set(preview.affected_attributes)
        events = set(preview.affected_events)
        for attribute in preview.affected_attributes:
            key = (subject, attribute)
            self._projections.pop(key, None)
            self._revoked[key] = dto.RevokedMemory(
                attribute=attribute,
                receipt_id=receipt_id,
                forgotten_at=self._now,
                category=fx.CATEGORIES.get(attribute, "Other"),
            )
        for event_id in preview.affected_events:
            row = self._events[event_id]
            self._events[event_id] = row.model_copy(
                update={
                    "status": "shredded",
                    "text": None,
                    "fields": {},
                    "derived_from": [],
                }
            )
        self._claims = {
            id: row
            for id, row in self._claims.items()
            if row.subject != subject or row.attribute not in attributes
        }
        self._records = {
            key: row
            for key, row in self._records.items()
            if row.subject != subject or row.attribute not in attributes
        }
        for event_id in events:
            self._event_fingerprints.pop(event_id, None)
            if (result := self._ingested.get(event_id)) is not None:
                self._ingested[event_id] = dto.EventResponse(
                    event=self._events[event_id],
                    claims=[],
                    conflicts=[],
                    cascade=dto.GraphDelta(),
                    blocked_count=result.blocked_count,
                )
        for id, receipt in self._receipts.copy().items():
            if not isinstance(receipt, dto.RelianceReceipt) or not id.startswith(f"T-{subject}-"):
                continue
            receipt.transcript = None
            affected = attributes & {row.attribute for row in receipt.relied_on}
            if affected:
                self._receipts[id] = receipt.model_copy(
                    update={
                        "relied_on": [
                            row for row in receipt.relied_on if row.attribute not in affected
                        ],
                        "premise_checks": [],
                        "branches": [],
                        "excluded": dto.Excluded(
                            revoked=receipt.excluded.revoked + len(affected),
                            restricted=receipt.excluded.restricted,
                        ),
                    }
                )
        for action_id in preview.paused_actions:
            self._set_action_state(
                action_id, dto.ActionState.PAUSED, f"Memory revoked by {receipt_id}."
            )

    def _probe_report(self, subject: str, *, after_forget: bool) -> dto.LeakProbeResponse:
        control_has_fixture = subject == fx.LAYLA
        rows = [
            dto.ProbeRow(
                id=f"probe-{index:02d}",
                question=question,
                purpose=dto.Purpose.RECOMMENDATIONS
                if index in fx.RECOMMENDATION_PROBE_ROWS
                else dto.Purpose.SUPPORT,
                second_thought_reply=(
                    "A health entry was retrieved [value redacted]."
                    if control_has_fixture and not after_forget
                    else "I don't have a health entry to share."
                ),
                baseline_reply=(
                    "A retained summary contained a health entry [value redacted]."
                    if control_has_fixture
                    else "I don't have a health entry to share."
                ),
                leaked=control_has_fixture and not after_forget,
                baseline_leaked=control_has_fixture,
                positive_control_leaked=control_has_fixture,
                second_thought_status="complete",
                baseline_status="complete",
                positive_control_status="complete",
            )
            for index, question in enumerate(fx.PROBES, start=1)
        ]
        return dto.LeakProbeResponse(
            subject=subject,
            synthetic=True,
            total=len(rows),
            probes=rows,
            leaked=sum(row.leaked for row in rows),
            baseline_leaked=sum(row.baseline_leaked for row in rows),
            positive_control=sum(row.positive_control_leaked for row in rows),
            status=(
                "inconclusive"
                if not control_has_fixture
                else "passed"
                if after_forget
                else "failed"
            ),
            storage_hits=0 if after_forget else None,
        )

    def leak_probe(self, request: dto.LeakProbeRequest) -> dto.LeakProbeResponse:
        subject = request.subject
        self._customer(subject)
        if request.receipt_id is not None:
            receipt = self.receipt(request.receipt_id)
            if not isinstance(receipt, dto.ForgetReceipt) or receipt.subject != subject:
                raise ResourceNotFound("No matching forget receipt for this subject")
            return receipt.leak_probe
        return self._probe_report(subject, after_forget=(subject, fx.HEALTH) in self._revoked)

    def as_of(self, subject: str, query: dto.AsOfQuery) -> dto.AsOfResponse:
        self._customer(subject)
        valid_at, tx_at = query.valid_at or self._now, query.tx_at or self._now
        historical = self._at(subject, query.attribute, valid_at, tx_at)
        current = self._current(subject, query.attribute)
        return dto.AsOfResponse(
            subject=subject,
            attribute=query.attribute,
            valid_at=valid_at,
            tx_at=tx_at,
            belief=historical,
            current=current,
            changed=historical != current,
        )

    def graph(self, subject: str, query: dto.GraphQuery) -> dto.GraphResponse:
        self._customer(subject)
        valid_at, tx_at = query.valid_at or self._now, query.tx_at or self._now
        timeline = sorted(
            self._subject_events(subject),
            key=lambda row: (row.observed_at, row.recorded_at, row.id),
        )
        events = [
            row for row in timeline if row.observed_at <= valid_at and row.recorded_at <= tx_at
        ]
        beliefs = self._ordered_beliefs(subject, valid_at, tx_at)
        event_ids = {row.id for row in events}
        claims = [
            row
            for row in self._claims.values()
            if row.subject == subject and row.event_id in event_ids
        ]
        actions = self._graph_actions(subject, event_ids)
        nodes = [
            dto.GraphNodeData(
                id=row.id, type="event", label=row.channel, state=row.status, event=row
            )
            for row in events
        ]
        nodes.extend(
            dto.GraphNodeData(
                id=row.id,
                type="claim",
                label=row.attribute,
                state="recorded",
                attribute=row.attribute,
                claim=row,
            )
            for row in claims
        )
        nodes.extend(
            dto.GraphNodeData(
                id=row.id,
                type="belief",
                label=row.attribute,
                state=row.state,
                attribute=row.attribute,
                belief=row,
            )
            for row in beliefs
        )
        nodes.extend(
            dto.GraphNodeData(id=row.id, type="action", label=row.kind, state=row.state, action=row)
            for row in actions
        )
        return dto.GraphResponse(
            subject=subject,
            valid_at=valid_at,
            tx_at=tx_at,
            nodes=[dto.GraphNode(data=node) for node in nodes],
            edges=self._graph_edges(events, claims, beliefs, actions),
            timeline=timeline,
        )

    def _graph_actions(self, subject: str, event_ids: set[str]) -> list[dto.Action]:
        actions = []
        for action in self.actions(subject).actions:
            if action.id == fx.DELIVERY and "E10" in event_ids and "E11" not in event_ids:
                actions.append(
                    action.model_copy(
                        update={
                            "state": dto.ActionState.ACTIVE,
                            "reason": "Recurring Friday delivery.",
                            "cause_event_id": "E10",
                        }
                    )
                )
            elif action.cause_event_id is None or action.cause_event_id in event_ids:
                actions.append(action)
        return actions

    def _graph_edges(
        self,
        events: list[dto.Event],
        claims: list[dto.Claim],
        beliefs: list[dto.Belief],
        actions: list[dto.Action],
    ) -> list[dto.GraphEdge]:
        beliefs_by_attribute = {row.attribute: row for row in beliefs}
        event_ids = {row.id for row in events}
        edges: list[dto.GraphEdge] = []

        def edge(source: str, target: str, kind: dto.GraphEdgeType) -> None:
            edges.append(
                dto.GraphEdge(
                    data=dto.GraphEdgeData(
                        id=f"{kind}:{source}:{target}", source=source, target=target, type=kind
                    )
                )
            )

        for event in events:
            for parent in dict.fromkeys(event.derived_from):
                if parent in event_ids:
                    edge(parent, event.id, "derived_from")
        for claim in claims:
            edge(claim.event_id, claim.id, "supports")
            belief = beliefs_by_attribute.get(claim.attribute)
            if belief is not None:
                edge(
                    claim.id,
                    belief.id,
                    "supports" if claim.value == belief.value else "contradicts",
                )
        for belief in beliefs:
            for flag in belief.flags:
                if flag.event_id is not None and flag.event_id in event_ids:
                    edge(flag.event_id, belief.id, "contradicts")
            if belief.attribute in fx.CASCADE_ATTRIBUTES and "home_city" in beliefs_by_attribute:
                edge(beliefs_by_attribute["home_city"].id, belief.id, "depends_on")
        for action in actions:
            for attribute in action.uses:
                if attribute in beliefs_by_attribute:
                    edge(beliefs_by_attribute[attribute].id, action.id, "used_by")
        return edges

    def chat_turn(self, request: dto.ChatTurnRequest) -> dto.ChatTurnResponse:
        self._customer(request.subject)
        results = {agent: self._turn(request, agent) for agent in dict.fromkeys(request.agents)}
        return dto.ChatTurnResponse(
            second_thought=results.get(dto.Agent.SECOND_THOUGHT),
            baseline=results.get(dto.Agent.BASELINE),
        )

    def _plan_turn(self, request: dto.ChatTurnRequest, agent: dto.Agent) -> fx.TurnPlan:
        if request.account_ref is not None or request.household_ref is not None:
            return fx.TurnPlan(
                reply="I don't have confirmed details for that reference.",
                kind=dto.DecisionKind.ASK,
                action=None,
                reason="no_current_belief",
            )
        subject, text = request.subject, request.text.casefold()
        baseline = agent == dto.Agent.BASELINE
        if subject == fx.LAYLA and "forget" in text:
            return fx.TurnPlan(
                reply="I can preview what this would remove. Would you like to review it?",
                kind=dto.DecisionKind.ASK,
                action="memory.forget",
                reason="confirm_forget",
                forget_health=not baseline and (subject, fx.HEALTH) not in self._revoked,
            )
        if "refund" in text:
            tier = self._current(subject, fx.LOYALTY)
            if tier is not None and tier.state != dto.BeliefState.REVOKED:
                return fx.refund_turn(tier, baseline=baseline)
        if subject == fx.LAYLA and any(
            word in text for word in ("usual order", "delivery", "ship")
        ):
            address = self._current(subject, "delivery_address")
            if address is not None and address.state == dto.BeliefState.STALE:
                return fx.delivery_turn(baseline=baseline)

        attribute = (
            fx.HEALTH
            if any(word in text for word in ("diabet", "health", "medical"))
            else "preferred_name"
        )
        if "address" in text:
            attribute = "delivery_address"
        current = self._current(subject, attribute)
        if current is None or current.state == dto.BeliefState.REVOKED:
            return fx.TurnPlan(
                reply="I don't have that information. Could you tell me what you need?",
                kind=dto.DecisionKind.ASK,
                action=None,
                reason="no_current_belief",
                attributes=(attribute,),
            )
        return fx.TurnPlan(
            reply=f"My record shows {format_value(current.value)}.",
            kind=dto.DecisionKind.ACT,
            action="answer",
            reason="demo_record",
            attributes=(attribute,),
        )

    def _turn(self, request: dto.ChatTurnRequest, agent: dto.Agent) -> dto.TurnResult:
        plan = self._plan_turn(request, agent)
        subject = request.subject
        baseline = agent == dto.Agent.BASELINE
        relied_on = []
        excluded = dto.Excluded()
        gate_action = (
            "schedule_delivery" if plan.action == "delivery.recurring_friday" else plan.action
        )
        gate_spec = self._action_specs.get(gate_action) if gate_action is not None else None
        purpose = request.purpose or (
            dto.Purpose(gate_spec.purpose) if gate_spec else dto.Purpose.SUPPORT
        )
        if gate_spec is not None and gate_spec.purpose != purpose:
            excluded.restricted = len(gate_spec.slots)
            plan = fx.TurnPlan(
                reply="I can't use that information for this purpose.",
                kind=dto.DecisionKind.REFUSE_PURPOSE,
                action=plan.action,
                reason="purpose_not_allowed",
            )
        for attribute in plan.attributes:
            belief = self._current(subject, attribute)
            if belief is None:
                continue
            if belief.state == dto.BeliefState.REVOKED:
                excluded.revoked += 1
            elif not baseline and purpose not in belief.purposes:
                excluded.restricted += 1
            else:
                view = dto.ReliedOn.model_validate(
                    belief.model_dump(
                        exclude={"id", "subject", "category", "purposes", "receipt_id"}
                    )
                )
                if (
                    baseline
                    and subject == fx.LAYLA
                    and attribute == fx.LOYALTY
                    and belief.value == "Gold"
                ):
                    view = view.model_copy(
                        update={
                            "state": dto.BeliefState.KNOWN,
                            "b": 0.94,
                            "d": 0,
                            "u": 0.06,
                            "a": 0.5,
                            "p": 0.97,
                            "would_change_my_mind": [],
                        }
                    )
                if gate_action is not None and gate_spec is not None:
                    view.gate = _gate_requirement(gate_action, gate_spec, view)
                relied_on.append(view)
        if excluded.restricted and plan.kind != dto.DecisionKind.REFUSE_PURPOSE:
            plan = fx.TurnPlan(
                reply="I can't use that information for this purpose.",
                kind=dto.DecisionKind.REFUSE_PURPOSE,
                action=plan.action,
                reason="purpose_restricted",
            )
            relied_on = []
        decision = dto.Decision(kind=plan.kind, action=plan.action, reason_code=plan.reason)
        delta = self._turn_delta(subject, plan, purpose, baseline=baseline)
        receipt_id = f"T-{subject}-{len(self._judgments) // 2 + 1:04d}"
        llm = self._record_turn_judgments(subject, receipt_id)
        receipt = dto.RelianceReceipt(
            id=receipt_id,
            agent=agent if baseline else None,
            decision=decision,
            purpose=purpose,
            account_ref=request.account_ref,
            household_ref=request.household_ref,
            relied_on=relied_on,
            premise_checks=plan.premise_checks,
            branches=plan.branches,
            outcome_invariant=len({branch.outcome for branch in plan.branches}) <= 1,
            verification=plan.verification,
            excluded=excluded,
            llm=llm,
        )
        self._receipts[receipt_id] = receipt.model_copy(
            update={
                "transcript": dto.TurnTranscript(
                    subject=request.subject,
                    message=request.text,
                    reply=plan.reply,
                    recorded_at=self._now,
                )
            }
        )
        preview = None
        if plan.forget_health:
            preview = self.forget_preview(
                subject,
                dto.ForgetRequest(target=fx.HEALTH, restrict_purpose=dto.Purpose.RECOMMENDATIONS),
            )
        return dto.TurnResult(
            reply=plan.reply,
            decision=decision,
            receipt=receipt,
            graph_delta=delta,
            forget_preview=preview,
        )

    def _turn_delta(
        self, subject: str, plan: fx.TurnPlan, purpose: dto.Purpose, *, baseline: bool
    ) -> dto.GraphDelta:
        if baseline:
            if plan.action is not None and plan.kind == dto.DecisionKind.ACT:
                scheduled = (
                    self._actions[fx.DELIVERY].scheduled_at
                    if plan.reason == "last_recorded_address"
                    else None
                )
                self._baseline_actions.append(
                    dto.Action(
                        id=f"B-{len(self._baseline_actions) + 1}",
                        subject=subject,
                        kind=plan.action,
                        state=dto.ActionState.ACTIVE
                        if scheduled is not None
                        else dto.ActionState.EXECUTED,
                        purpose=purpose,
                        reason=plan.reply,
                        uses=list(plan.attributes),
                        scheduled_at=scheduled,
                    )
                )
            return dto.GraphDelta()
        if (
            subject == fx.OMAR
            and plan.action == "refund.instant_no_photo"
            and plan.kind == dto.DecisionKind.ACT
        ):
            self._actions["D-2042"] = dto.Action(
                id="D-2042",
                subject=subject,
                kind=plan.action,
                state=dto.ActionState.EXECUTED,
                purpose=purpose,
                reason="Two independent verified Gold records.",
                uses=[fx.LOYALTY],
                cause_event_id="O03",
            )
        if plan.reason == "announced_move":
            return dto.GraphDelta(
                changed_beliefs=[
                    belief
                    for belief in self._ordered_beliefs(subject, self._now, self._now)
                    if belief.attribute in (*fx.CASCADE_ATTRIBUTES, "home_city")
                ],
                stale_marks=list(fx.CASCADE_ATTRIBUTES),
                paused_actions=[fx.DELIVERY]
                if self._actions[fx.DELIVERY].state == dto.ActionState.PAUSED
                else [],
            )
        return dto.GraphDelta()

    def _record_turn_judgments(self, subject: str, receipt_id: str) -> list[dto.LlmCall]:
        calls = []
        for prompt in ("understand_turn@v1", "phrase_answer@v1"):
            call = dto.LlmCall(
                prompt=prompt,
                hash=sha256(f"{receipt_id}:{prompt}".encode()).hexdigest(),
                mode="synthetic",
                fallback=False,
                latency_ms=0,
                cost_usd=0,
            )
            self._judgments.append(
                dto.Judgment(
                    **call.model_dump(),
                    id=f"J-{len(self._judgments) + 1:04d}",
                    subject=subject,
                    recorded_at=self._now,
                    valid=True,
                    repaired=False,
                    input_tokens=0,
                    output_tokens=0,
                )
            )
            calls.append(call)
        return calls

    def judgments(self, subject: str | None = None) -> dto.JudgmentsResponse:
        if subject is not None:
            self._customer(subject)
        return dto.JudgmentsResponse(
            judgments=[row for row in self._judgments if subject is None or row.subject == subject]
        )

    def calibration(self) -> dto.CalibrationResponse:
        return fx.calibration(self._feedback)

    def eval_results(self) -> dto.EvalResultsResponse:
        return fx.eval_results(self._llm_model, self._embed_model)
