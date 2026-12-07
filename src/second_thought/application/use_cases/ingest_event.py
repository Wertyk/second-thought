"""Record evidence durably before invoking extraction and finalize claims atomically."""

import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from threading import Lock
from typing import Protocol, override
from uuid import NAMESPACE_URL, uuid4, uuid5

from pydantic import JsonValue

from second_thought.application import dto
from second_thought.application.ports.models import ReplayMiss
from second_thought.application.ports.privacy import PrivacyWrites
from second_thought.application.ports.storage import (
    ClaimCandidate,
    ClaimExtractor,
    Clock,
    EventModels,
    EventStore,
    KeyVault,
    LedgerClaim,
    LedgerEvent,
    UnitOfWork,
)
from second_thought.application.use_cases.engine import OperationConflict, ResourceNotFound
from second_thought.application.use_cases.read_beliefs import Projection, event_dto
from second_thought.domain.model.registry import AttributeSpec, Registry, ScopeKind
from second_thought.domain.services.normalization import normalize_text, normalized_key
from second_thought.domain.services.provenance import (
    ClaimOrigin,
    ClaimSlot,
    basis_for,
    provenance_for,
    strongest,
)


@dataclass(frozen=True, slots=True)
class EventImport:
    """An event and its transaction time from a trusted replay source."""

    request: dto.EventRequest
    recorded_at: datetime


class _TimedEventStore(EventStore, Protocol):
    @override
    def claims_for(
        self, event_id: str, *, tx_at: datetime | None = None
    ) -> Sequence[dto.Claim]: ...


def _check_import_time(event: LedgerEvent, imported_at: datetime | None) -> None:
    if imported_at is not None and event.recorded_at != imported_at:
        raise OperationConflict("Event already exists at a different transaction time")


def _normalize(
    registry: Registry, attribute: str, spec: AttributeSpec, value: JsonValue
) -> JsonValue:
    match spec.value_type, value:
        case "string", str(text):
            value = normalize_text(registry, attribute, text)
            if not value:
                return None
        case "integer", int() if type(value) is int:
            pass
        case "boolean", bool():
            pass
        case "object", dict():
            pass
        case _:
            return None

    if spec.domain.kind == "closed":
        return next(
            (
                item
                for item in spec.domain.values
                if (
                    isinstance(item, str)
                    and isinstance(value, str)
                    and normalized_key(item) == normalized_key(value)
                )
                or (type(item) is type(value) and item == value)
            ),
            None,
        )
    return value


def explicit_scope(request: dto.EventRequest) -> tuple[ScopeKind, str] | None:
    if "scope" not in request.meta:
        return None
    scope = request.meta["scope"]
    if isinstance(scope, dict):
        kind, ref = scope.get("kind"), scope.get("ref")
        if (
            isinstance(kind, str)
            and kind in ("self", "account", "household", "order", "policy")
            and isinstance(ref, str)
            and ref
            and ref == ref.strip()
            and ref.isprintable()
            and (kind != "self" or ref == request.subject)
        ):
            return kind, ref
    raise OperationConflict("Scope requires a supported kind and a valid reference")


def scoped_references(request: dto.EventRequest) -> dict[ScopeKind, str]:
    refs: dict[ScopeKind, str] = {}
    for kind in ("account", "household"):
        ref = request.meta.get(f"{kind}_ref")
        if isinstance(ref, str) and ref:
            refs[kind] = ref
    return refs


def claim_scope(request: dto.EventRequest, spec: AttributeSpec) -> tuple[ScopeKind, str | None]:
    scope = explicit_scope(request)
    if scope is not None and scope[0] in spec.scope_kinds:
        return scope
    refs = scoped_references(request)
    return next(
        ((kind, refs[kind]) for kind in spec.scope_kinds if kind in refs),
        (spec.scope_kinds[0], None),
    )


class IngestEvent:
    def __init__(  # noqa: PLR0913
        self,
        store: _TimedEventStore,
        uow: UnitOfWork,
        vault: KeyVault,
        extractor: ClaimExtractor,
        *,
        clock: Clock,
        registry: Registry,
        projection: Projection | None = None,
        models: EventModels | None = None,
        privacy: PrivacyWrites | None = None,
    ) -> None:
        self._store = store
        self._uow = uow
        self._vault = vault
        self._extractor = extractor
        self._clock = clock
        self._registry = registry
        self._projection = projection
        self._models = models
        self._extractions = tuple(Lock() for _ in range(64))
        self._privacy = privacy

    def execute(self, request: dto.EventRequest) -> dto.EventResponse:
        return self._execute(request, imported_at=None)

    def record_message(self, request: dto.EventRequest) -> dto.EventResponse:
        return self._execute(request, imported_at=None, extract=False)

    def begin_turn(self, request: dto.ChatTurnRequest, purpose: dto.Purpose) -> LedgerEvent:
        # Match retries only while the original turn is pending. An identical
        # utterance in a later turn is new evidence.
        key = self._vault.value_key(
            request.subject, "chat_turn", request.model_dump_json().encode()
        )
        meta: dict[str, JsonValue] = {"turn_retry_key": key.hex()}
        if request.account_ref is not None:
            meta["account_ref"] = request.account_ref
        if request.household_ref is not None:
            meta["household_ref"] = request.household_ref
        payload = dto.EventRequest(
            subject=request.subject,
            channel=request.channel,
            text=request.text,
            purposes=[purpose],
            meta=meta,
        )
        with self._uow.transaction():
            return next(
                (
                    event
                    for event in self._store.pending(request.subject, request.channel)
                    if event.request == payload
                ),
                None,
            ) or self._record(payload, imported_at=None)

    def pending_turn(self, event_id: str) -> LedgerEvent:
        event = self._store.get(event_id)
        if event is None or event.status != "pending_extraction":
            raise OperationConflict("The pending chat turn is no longer available")
        return event

    def finish_turn(
        self, event: LedgerEvent, traces: list[dto.LlmCall], *, capture: bool, extract: bool
    ) -> dto.EventResponse:
        return self._finish(
            event,
            models=self._models if extract else None,
            traces=traces,
            capture=capture and self._models is not None,
            extract=extract and self._models is not None,
        )

    def would_quarantine(self, request: dto.EventRequest) -> bool:
        if self._privacy is None:
            return False
        now = self._clock.now()
        return self._privacy.preflight(
            LedgerEvent(
                "",
                request.subject,
                request.observed_at or now,
                now,
                "pending_extraction",
                request,
            )
        )

    def resolve(self, request: dto.EventRequest, *, learn: bool = True) -> dto.EventResponse:
        if not request.fields or any(
            (spec := self._registry.attributes.get(attr)) is None
            or _normalize(self._registry, attr, spec, value) is None
            for attr, value in request.fields.items()
        ):
            raise OperationConflict("The resolution does not match the attribute domain")
        return self._execute(request, imported_at=None, resolution=True, learn=learn)

    def import_event(self, entry: EventImport) -> dto.EventResponse:
        """Use deterministic extraction of trusted fields and metadata to preserve seed history."""
        recorded_at = entry.recorded_at
        if recorded_at.utcoffset() is None:
            raise OperationConflict("Imported transaction time requires a timezone")
        observed_at = entry.request.observed_at
        if observed_at is not None and recorded_at < observed_at:
            raise OperationConflict("Imported transaction time precedes the observation")
        # Match the ledger's timestamp precision when replaying an existing import.
        recorded_at = recorded_at.replace(microsecond=recorded_at.microsecond // 1000 * 1000)
        return self._execute(entry.request, imported_at=recorded_at)

    def _execute(
        self,
        request: dto.EventRequest,
        *,
        imported_at: datetime | None,
        resolution: bool = False,
        learn: bool = True,
        extract: bool = True,
    ) -> dto.EventResponse:
        with self._uow.transaction():
            event = self._record(request, imported_at=imported_at)
            if event.status != "pending_extraction":
                return self._response(event, tx_at=imported_at)

        models = self._models if extract and not resolution and bool(event.payload().text) else None
        if models is None:
            return self._finish(
                event, resolution=resolution, learn=learn, extract=extract, tx_at=imported_at
            )

        # Same-event retries share the pending extraction. Hold no SQLite write lock across I/O.
        with self._extractions[hash(event.id) % len(self._extractions)]:
            current = self._store.get(event.id)
            if current is None:
                raise ResourceNotFound("The recorded event is unavailable")
            if current.status != "pending_extraction":
                return self._response(current, tx_at=imported_at)
            return self._finish(
                current, models=models, model_extraction=imported_at is None, tx_at=imported_at
            )

    def _finish(  # noqa: PLR0913, PLR0912
        self,
        event: LedgerEvent,
        *,
        models: EventModels | None = None,
        resolution: bool = False,
        learn: bool = True,
        extract: bool = True,
        traces: list[dto.LlmCall] | None = None,
        capture: bool = True,
        model_extraction: bool = True,
        tx_at: datetime | None = None,
    ) -> dto.EventResponse:
        if self._privacy is not None and self._privacy.preflight(event):
            models = None
        candidates: Sequence[ClaimCandidate] = ()
        succeeded = True
        extractor = self._extractor.name
        conflicts = ()
        if extract and event.subject is not None and event.source.channel != "agent_reply":
            try:
                extraction_input = event.payload().model_copy(
                    update={"observed_at": event.observed_at}
                )
                if models is not None and model_extraction:
                    candidates, trace = models.extract(event)
                    if traces is not None:
                        traces.append(trace)
                    if trace.mode != "offline" and not trace.fallback:
                        extractor = trace.prompt
                else:
                    candidates = self._extractor.extract(extraction_input)
            except ReplayMiss:
                raise
            except Exception:
                # Extractor errors can contain private payloads.
                succeeded = False
        claims = []
        if capture and models is not None:
            with self._uow.transaction():
                claims = self._prepare_claims(event, candidates, extractor)
        if capture and models is not None and (model_extraction or not claims):
            accepted, trace = models.judge(event, claims)
            conflicts = tuple(accepted)
            if traces is not None and trace is not None:
                traces.append(trace)

        with self._uow.transaction():
            current = self._store.get(event.id)
            if current is None:
                raise ResourceNotFound("The recorded event is unavailable")
            if current.status == "pending_extraction":
                prepared = candidates
                if capture and self._privacy is not None:
                    prepared = self._privacy.explicit_candidates(current, candidates)
                accepted = self._prepare_claims(current, prepared, extractor) if capture else []
                if self._privacy is not None:
                    current, accepted = self._privacy.screen(current, accepted)
                self._store.append_claims(accepted)
                if (
                    conflicts
                    and models is not None
                    and current.request is not None
                    and succeeded
                    and claims == accepted
                ):
                    models.apply(current, conflicts)
                self._store.finish_extraction(event.id, succeeded=succeeded)
                if current.request is None:
                    return self._response(current, tx_at=tx_at)
                if self._projection is not None:
                    self._projection.record(
                        current, accepted, self._clock.now(), resolution=resolution, learn=learn
                    )
            return self._response(current, tx_at=tx_at)

    def _record(self, request: dto.EventRequest, *, imported_at: datetime | None) -> LedgerEvent:
        if request.subject == "":
            raise OperationConflict("A subject identifier cannot be empty")
        explicit_scope(request)
        previous = None
        if request.idempotency_key is not None:
            previous = self._store.by_idempotency_key(request.idempotency_key)
            if previous is not None:
                if previous.subject != request.subject:
                    raise OperationConflict("Idempotency key is already in use")
                _check_import_time(previous, imported_at)
                # Preserve key-based retries after shredding removes the payload.
                if previous.id != request.event_id or previous.request is None:
                    return previous

        if request.event_id is not None:
            previous = previous or self._store.get(request.event_id)
            if previous is not None:
                if (
                    previous.request is None
                    or previous.request.model_dump() != request.model_dump()
                ):
                    raise OperationConflict("Event ID is already in use")
                _check_import_time(previous, imported_at)
                return previous

        recorded_at = self._clock.now() if imported_at is None else imported_at
        event = LedgerEvent(
            request.event_id or uuid4().hex,
            request.subject,
            request.observed_at or recorded_at,
            recorded_at,
            "pending_extraction",
            request,
        )
        for parent_id in event.parents:
            parent = self._store.get(parent_id)
            if parent is None or parent.subject != event.subject:
                raise ResourceNotFound("A source event is unavailable for this subject")
            if imported_at is not None and parent.recorded_at > recorded_at:
                raise OperationConflict("A source event was recorded after the imported event")
            if parent.status == "pending_extraction":
                raise OperationConflict("A source event is still being extracted")
        self._store.append(event)
        return event

    def _prepare_claims(
        self, event: LedgerEvent, candidates: Sequence[ClaimCandidate], extractor: str
    ) -> list[LedgerClaim]:
        if event.subject is None or not candidates:
            return []
        parents = self._store.parent_claims(event)
        result = []
        seen: set[ClaimSlot] = set()
        for candidate in candidates:
            claim = self._claim(event, event.subject, candidate, parents, extractor)
            if claim is not None and claim.origin.slot not in seen:
                seen.add(claim.origin.slot)
                result.append(claim)
        return result

    def _claim(
        self,
        event: LedgerEvent,
        subject: str,
        candidate: ClaimCandidate,
        parents: Sequence[ClaimOrigin],
        extractor: str,
    ) -> LedgerClaim | None:
        attribute = candidate.attribute
        spec = self._registry.attributes.get(attribute)
        if spec is None:
            return None
        value = _normalize(self._registry, attribute, spec, candidate.value)
        if value is None:
            return None

        canonical = (
            normalized_key(value, attribute=attribute)
            if isinstance(value, str)
            else json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        )
        key = self._vault.value_key(subject, attribute, canonical.encode())
        kind, ref = claim_scope(event.payload(), spec)
        slot = ClaimSlot(attribute, key, kind, candidate.polarity, ref if kind != "self" else None)
        matches = [parent for parent in parents if parent.slot == slot]
        action_ref = event.payload().meta.get("crm_writeback_id")
        action_id = action_ref if isinstance(action_ref, str) else None
        crm = event.source.channel in {"crm_sync", "crm_import"}
        logged = self._store.writeback_claims(event, slot, action_id) if crm else ()
        writeback = crm and (
            event.source.channel == "crm_sync" or action_id is not None or bool(logged)
        )
        source = replace(event.source, channel="crm_sync") if writeback else event.source
        basis = basis_for(source, candidate.basis, linked=bool(event.parents))
        if source.role == "system" and event.payload().source_ref is not None:
            basis = "restated"
        premises: Sequence[ClaimOrigin] = ()
        parent = None
        if basis == "inferred":
            dependencies = {item.attr for item in spec.depends_on}
            premises = [p for p in parents if p.slot == slot or p.slot.attribute in dependencies]
            if not spec.inference.allowed:
                if not candidate.premise_mention:
                    return None
                premises = matches
            elif not premises:
                premises = parents
            if not premises:
                return None
            parent = strongest(premises, self._registry)
        elif basis in {"restated", "hearsay"}:
            parent = strongest(logged or matches, self._registry)

        origin = provenance_for(
            source,
            event_id=event.id,
            subject=subject,
            observed_at=event.observed_at,
            basis=basis,
            parent=parent,
        )
        identity = [event.id, attribute, key.hex(), slot.polarity]
        if slot.scope_ref is not None:
            identity.extend((slot.scope_kind, slot.scope_ref))
        claim_id = uuid5(NAMESPACE_URL, json.dumps(identity)).hex
        valid_from, valid_from_hi, valid_to = _validity(candidate, slot, parent)
        return LedgerClaim(
            event.id,
            subject,
            ClaimOrigin(
                claim_id, slot, origin, candidate.hedge, valid_from, valid_from_hi, valid_to
            ),
            event.recorded_at,
            value,
            candidate.quote,
            extractor,
            tuple(p.claim_id for p in premises),
        )

    def _response(self, event: LedgerEvent, *, tx_at: datetime | None) -> dto.EventResponse:
        now = self._clock.now() if tx_at is None else tx_at
        return dto.EventResponse(
            event=event_dto(event),
            claims=list(self._store.claims_for(event.id, tx_at=now)),
            conflicts=self._projection.conflicts(event.id) if self._projection is not None else [],
            cascade=self._projection.delta(event, now)
            if self._projection is not None
            else dto.GraphDelta(),
            blocked_count=self._privacy.blocked_count(event.id) if self._privacy else 0,
            pending_consents=self._privacy.pending_for(event.id) if self._privacy else [],
        )


def _validity(
    candidate: ClaimCandidate, slot: ClaimSlot, parent: ClaimOrigin | None
) -> tuple[datetime | None, datetime | None, datetime | None]:
    if parent is not None and parent.slot == slot:
        return parent.valid_from, parent.valid_from_hi, parent.valid_to
    return candidate.valid_from, candidate.valid_from_hi, None
