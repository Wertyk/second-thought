"""Record evidence durably before invoking extraction and finalize claims atomically."""

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from uuid import NAMESPACE_URL, uuid4, uuid5

from pydantic import JsonValue

from second_thought.application import dto
from second_thought.application.ports.storage import (
    ClaimCandidate,
    ClaimExtractor,
    Clock,
    EventStore,
    KeyVault,
    LedgerClaim,
    LedgerEvent,
    UnitOfWork,
)
from second_thought.application.use_cases.engine import OperationConflict, ResourceNotFound
from second_thought.domain.model.registry import AttributeSpec, Registry
from second_thought.domain.services.normalization import normalize_text, normalized_key
from second_thought.domain.services.provenance import (
    ClaimOrigin,
    ClaimSlot,
    basis_for,
    provenance_for,
    strongest,
)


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


class IngestEvent:
    def __init__(  # noqa: PLR0913
        self,
        store: EventStore,
        uow: UnitOfWork,
        vault: KeyVault,
        extractor: ClaimExtractor,
        *,
        clock: Clock,
        registry: Registry,
    ) -> None:
        self._store = store
        self._uow = uow
        self._vault = vault
        self._extractor = extractor
        self._clock = clock
        self._registry = registry

    def execute(self, request: dto.EventRequest) -> dto.EventResponse:
        with self._uow.transaction():
            event = self._record(request)
            if event.status != "pending_extraction":
                return self._response(event)

        # The pending event and its key are committed before crossing the extractor boundary.
        candidates = ()
        succeeded = True
        if event.subject is not None and event.source.channel != "agent_reply":
            try:
                extraction_input = event.payload().model_copy(
                    update={"observed_at": event.observed_at}
                )
                candidates = tuple(self._extractor.extract(extraction_input))
            except Exception:
                # The extractor may include private payloads in errors.
                succeeded = False

        with self._uow.transaction():
            current = self._store.get(event.id)
            if current is None:
                raise ResourceNotFound("The recorded event is unavailable")
            if current.status == "pending_extraction":
                claims = self._prepare_claims(current, candidates)
                self._store.append_claims(claims)
                self._store.finish_extraction(event.id, succeeded=succeeded)
            return self._response(current)

    def _record(self, request: dto.EventRequest) -> LedgerEvent:
        if request.subject == "":
            raise OperationConflict("A subject identifier cannot be empty")
        if request.idempotency_key is not None:
            previous = self._store.by_idempotency_key(request.idempotency_key)
            if previous is not None:
                if previous.subject != request.subject:
                    raise OperationConflict("Idempotency key is already in use")
                return previous

        if request.event_id is not None:
            previous = self._store.get(request.event_id)
            if previous is not None:
                if (
                    previous.request is None
                    or previous.request.model_dump() != request.model_dump()
                ):
                    raise OperationConflict("Event ID is already in use")
                return previous

        recorded_at = self._clock.now()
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
            if parent.status == "pending_extraction":
                raise OperationConflict("A source event is still being extracted")
        self._store.append(event)
        return event

    def _prepare_claims(
        self, event: LedgerEvent, candidates: Sequence[ClaimCandidate]
    ) -> list[LedgerClaim]:
        if event.subject is None or not candidates:
            return []
        parents = self._store.parent_claims(event)
        result = []
        seen: set[ClaimSlot] = set()
        for candidate in candidates:
            claim = self._claim(event, event.subject, candidate, parents)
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
    ) -> LedgerClaim | None:
        attribute = candidate.attribute
        spec = self._registry.attributes.get(attribute)
        if spec is None:
            return None
        value = _normalize(self._registry, attribute, spec, candidate.value)
        if value is None:
            return None

        canonical = (
            normalized_key(value)
            if isinstance(value, str)
            else json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        )
        key = self._vault.value_key(subject, attribute, canonical.encode())
        slot = ClaimSlot(attribute, key, spec.scope_kinds[0], candidate.polarity)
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
        claim_id = uuid5(
            NAMESPACE_URL, json.dumps([event.id, attribute, key.hex(), slot.polarity])
        ).hex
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
            self._extractor.name,
            tuple(p.claim_id for p in premises),
        )

    def _response(self, event: LedgerEvent) -> dto.EventResponse:
        request = event.request
        status = (
            "shredded"
            if event.status == "shredded"
            else ("unassigned" if event.subject is None else "recorded")
        )
        return dto.EventResponse(
            event=dto.Event(
                id=event.id,
                subject=event.subject,
                observed_at=event.observed_at,
                recorded_at=event.recorded_at,
                status=status,
                channel=request.channel if request else "shredded",
                who=request.who if request else "redacted",
                verified=request.verified if request else False,
                text=request.text if request else None,
                fields=request.fields if request else {},
                derived_from=list(event.parents),
                purposes=request.purposes if request else [],
            ),
            claims=list(self._store.claims_for(event.id)),
            conflicts=[],
            cascade=dto.GraphDelta(),
            blocked_count=0,
        )


def _validity(
    candidate: ClaimCandidate, slot: ClaimSlot, parent: ClaimOrigin | None
) -> tuple[datetime | None, datetime | None, datetime | None]:
    if parent is not None and parent.slot == slot:
        return parent.valid_from, parent.valid_from_hi, parent.valid_to
    return candidate.valid_from, candidate.valid_from_hi, None
