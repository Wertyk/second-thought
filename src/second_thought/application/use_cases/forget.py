"""Coordinate transactional erasure, physical hygiene, and signed receipts."""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from second_thought.application import dto
from second_thought.application.ports import Signer
from second_thought.application.ports.privacy import PrivacyStore, StorageScanTerms
from second_thought.application.ports.storage import Clock
from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.application.use_cases.leak_probe import (
    ATTRIBUTE,
    CATEGORY,
    LeakProbe,
    incomplete,
)
from second_thought.application.use_cases.read_beliefs import ReadBeliefs
from second_thought.domain.model.registry import Registry
from second_thought.domain.services.forget_plan import in_category

NOT_COVERED = (
    "Pre-forget volume snapshots",
    "Text already sent to a cloud LLM",
    "Copies outside the system, including the demo baseline",
    "Process memory",
    "Block-level storage remnants",
)


def canonical_receipt(receipt: dto.ForgetReceipt, *, signed: bool = False) -> bytes:
    # Keep signatures from before the optional report fields were introduced verifiable.
    payload = receipt.model_dump(mode="json", exclude=None if signed else {"signature"})
    if receipt.leak_probe.catalogue_version is None:
        report = payload["leak_probe"]
        report.pop("catalogue_version")
        for row in report["probes"]:
            for field in ("detectors", "baseline_detectors", "positive_control_detectors"):
                if not row[field]:
                    row.pop(field)
    return json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


_REQUEST_LEAD = r"(?:(?:can|could|would) you\s+)?(?:please\s+)?"
_FORGET = re.compile(rf"^(?:one more thing:\s*)?{_REQUEST_LEAD}(?:forget|erase|delete)\b", re.I)
_RESTRICT = re.compile(
    rf"{_REQUEST_LEAD}(?:restrict|(?:do not|don['\u2019]t|not) use|stop using)\b", re.I
)
_ALLOW = re.compile(
    r"^(?:yes(?:[, ]+you can remember (?:it|that|this))?|"
    r"i (?:give )?consent|you (?:can|may) remember (?:it|that|this))[.!]*$",
    re.I,
)
_DENY = re.compile(
    r"^(?:no(?:[, ]+(?:do not|don['\u2019]t) remember (?:it|that|this))?|"
    r"i (?:do not|don['\u2019]t) consent|(?:do not|don['\u2019]t) remember (?:it|that|this))[.!]*$",
    re.I,
)
_HEALTH = re.compile(r"\b(?:diabet\w*|t2d|blood sugar|metformin|health)\b", re.I)
_SUBJECT = re.compile(r"\b(?:everything about me|all (?:of )?my (?:data|information|records))\b")


@dataclass(frozen=True, slots=True)
class PrivacyReply:
    text: str
    reason: str
    kind: dto.DecisionKind = dto.DecisionKind.ASK
    preview: dto.ForgetPreview | None = None
    delta: dto.GraphDelta | None = None


def _target(text: str, registry: Registry, *, restriction: bool = False) -> str | None:
    targets = {
        attribute
        for attribute, spec in registry.attributes.items()
        if any(
            re.search(rf"\b{re.escape(alias)}\b", text, re.I)
            for alias in (spec.label.casefold(), attribute, spec.category)
        )
    }
    if not targets and _HEALTH.search(text) and "health_condition" in registry.attributes:
        targets.add("health" if restriction else "health_condition")
    if len(targets) == 1:
        return next(iter(targets))
    if not targets:
        categories = {
            category
            for spec in registry.attributes.values()
            for category in (spec.category, spec.category.split(".", 1)[0])
            if re.search(rf"\b{re.escape(category)} (?:data|information|records)\b", text, re.I)
        }
        if len(categories) == 1:
            return next(iter(categories))
    return None


def _purpose(text: str) -> dto.Purpose | None:
    purposes = [purpose for purpose in dto.Purpose if re.search(rf"\b{purpose}\b", text, re.I)]
    return purposes[0] if len(purposes) == 1 else None


class Forget:
    def __init__(
        self,
        store: PrivacyStore,
        beliefs: ReadBeliefs,
        clock: Clock,
        signer: Signer,
        registry: Registry,
    ) -> None:
        self.store = store
        self._beliefs = beliefs
        self._clock = clock
        self._signer = signer
        self._registry = registry
        self._probes: LeakProbe | None = None

    def attach_probes(self, probes: LeakProbe) -> None:
        self._probes = probes

    def chat(self, request: dto.ChatTurnRequest, *, read_only: bool) -> PrivacyReply | None:
        text = request.text.strip()
        if forget := _FORGET.match(text):
            return self._preview_turn(request.subject, text[forget.end() :])
        if _RESTRICT.match(text):
            return self._restrict_turn(request.subject, text, read_only=read_only)
        if _ALLOW.fullmatch(text) or _DENY.fullmatch(text):
            pending = self.store.pending(request.subject)
            if pending or text.casefold().strip(".!") not in {"yes", "no"}:
                return self._consent_turn(
                    request.subject,
                    pending,
                    allow=bool(_ALLOW.fullmatch(text)),
                    read_only=read_only,
                )
        return None

    def _preview_turn(self, subject: str, text: str) -> PrivacyReply:
        restriction = _RESTRICT.search(text)
        forget_text = text[: restriction.start()] if restriction else text
        target = _target(forget_text, self._registry)
        restrict_target = (
            _target(text[restriction.end() :], self._registry, restriction=True)
            if restriction
            else None
        )
        purpose = _purpose(text[restriction.end() :]) if restriction else None
        kind = "fact" if target in self._registry.attributes else "category"
        if _SUBJECT.search(forget_text.casefold()):
            kind, target = "subject", None
        elif match := re.search(r"^\s+(?:the )?event\s+([\w-]+)", forget_text, re.I):
            kind, target = "event", match[1]
        if (target is None and kind != "subject") or (
            restriction and not (restrict_target is not None and purpose is not None)
        ):
            return PrivacyReply("Which information should I forget?", "clarify_forget")
        preview = self.preview(
            subject,
            dto.ForgetRequest(
                kind=kind, target=target, restrict_target=restrict_target, restrict_purpose=purpose
            ),
        )
        return PrivacyReply(
            "Review the records affected and confirm if you want to forget them.",
            "confirm_forget",
            preview=preview,
        )

    def _restrict_turn(self, subject: str, text: str, *, read_only: bool) -> PrivacyReply:
        target = _target(text, self._registry, restriction=True)
        purpose = _purpose(text)
        if target is None or purpose is None:
            return PrivacyReply(
                "Which information and purpose should I restrict?", "clarify_restriction"
            )
        delta = (
            None
            if read_only
            else self.restrict(
                subject, dto.RestrictRequest(attribute=target, purpose=purpose)
            ).graph_delta
        )
        return PrivacyReply(
            f"I've restricted the use of that information for {purpose}.",
            "purpose_restricted",
            dto.DecisionKind.ACT,
            delta=delta,
        )

    def _consent_turn(
        self, subject: str, pending: Sequence[dto.PendingConsent], *, allow: bool, read_only: bool
    ) -> PrivacyReply:
        if len(pending) != 1:
            return PrivacyReply("Which information are you responding about?", "clarify_consent")
        delta = (
            None
            if read_only
            else self.consent(subject, pending[0].id, dto.ConsentRequest(allow=allow)).graph_delta
        )
        return PrivacyReply(
            "I've recorded your consent." if allow else "I've declined the request to remember it.",
            "consent_recorded",
            dto.DecisionKind.ACT,
            delta=delta,
        )

    def session_db_path(self) -> Path:
        return self.store.path

    def preview(self, subject: str, request: dto.ForgetRequest) -> dto.ForgetPreview:
        self._beliefs.require_subject(subject, all_time=True)
        return self.store.preview(subject, request, now=self._clock.now())

    def _covers_demo_fact(self, subject: str, request: dto.ForgetRequest, now: datetime) -> bool:
        if request.kind in {"fact", "category"}:
            target = (request.target or "").replace(":", ".")
            return target == ATTRIBUTE or in_category(CATEGORY, target)
        return ATTRIBUTE in self.store.preview(subject, request, now=now).affected_attributes

    def execute(self, subject: str, request: dto.ForgetRequest) -> dto.ForgetResponse:
        self._beliefs.require_subject(subject, all_time=True)
        with self.store.maintenance():
            self.recover()
            now = self._clock.now()
            receipt_id = uuid4().hex
            with self.store.transaction():
                control = (
                    self._probes.run(subject, control_only=True)
                    if self._probes is not None and self._covers_demo_fact(subject, request, now)
                    else None
                )
                preview, tombstone, terms = self.store.erase(subject, request, receipt_id, now)
                restriction = None
                paused = set(preview.paused_actions)
                restrict_target = request.restrict_target or request.target
                if request.restrict_purpose is not None and restrict_target is not None:
                    applied = self.store.restrict(
                        subject,
                        dto.RestrictRequest(
                            attribute=restrict_target, purpose=request.restrict_purpose
                        ),
                        now,
                    )
                    restriction = applied.restriction
                    paused.update(applied.graph_delta.paused_actions)
                draft = self._draft(subject, receipt_id, request, tombstone, preview.counts)
                draft = draft.model_copy(
                    update={
                        "leak_probe": control or draft.leak_probe,
                        "restriction": restriction,
                        "events_shredded": preview.affected_events,
                        "baseline_events": preview.direct_events,
                    }
                )
                self.store.save_receipt(draft)
            receipt = self._finish(draft, terms)
            return dto.ForgetResponse(
                receipt=receipt, graph_delta=dto.GraphDelta(paused_actions=sorted(paused))
            )

    def _draft(
        self,
        subject: str,
        receipt_id: str,
        request: dto.ForgetRequest,
        tombstone: dto.Tombstone,
        counts: dto.ErasureCounts,
    ) -> dto.ForgetReceipt:
        now = self._clock.now()
        return dto.ForgetReceipt(
            id=receipt_id,
            subject=subject,
            issued_at=now,
            sim_time=now,
            request=request,
            tombstone=tombstone,
            erased=counts,
            receipt_version=dto.FORGET_RECEIPT_VERSION,
            synthetic=False,
            signer=self._signer.public_key,
            hygiene=dto.Hygiene(fts_rebuilt=False, wal_checkpointed=False, vacuumed=False),
            leak_probe=dto.LeakProbeResponse(
                synthetic=False,
                subject=subject,
                status="not_run",
                total=0,
                leaked=0,
                baseline_leaked=0,
                positive_control=0,
                probes=[],
            ),
            not_covered=list(NOT_COVERED),
            signature="",
        )

    def _sign(self, draft: dto.ForgetReceipt) -> dto.ForgetReceipt:
        previous = self.store.previous_receipt()
        body = draft.model_copy(
            update={
                "prev_receipt_hash": sha256(canonical_receipt(previous, signed=True)).hexdigest()
                if previous
                else None,
            }
        )
        signed = body.model_copy(update={"signature": self._signer.sign(canonical_receipt(body))})
        self.store.save_receipt(signed)
        return signed

    def _finish(self, draft: dto.ForgetReceipt, terms: StorageScanTerms) -> dto.ForgetReceipt:
        self.store.finish_baseline(draft.baseline_events)
        hygiene = self.store.hygiene(terms, subject=draft.subject)
        probes = draft.leak_probe
        if self._probes is not None and probes.catalogue_version is not None:
            probes = self._probes.run(
                draft.subject,
                previous=probes.probes,
                receipt_id=draft.id,
                storage_hits=hygiene.storage_hits,
            )
        elif (hygiene.storage_hits or 0) > 0:
            probes = probes.model_copy(
                update={"status": "failed", "storage_hits": hygiene.storage_hits}
            )
        with self.store.transaction():
            if (existing := self.store.receipt(draft.id)) is not None:
                return existing
            return self._sign(
                draft.model_copy(
                    update={
                        "hygiene": hygiene,
                        "leak_probe": probes,
                        "not_covered": [
                            *draft.not_covered,
                            *(
                                ["Model-based verification was incomplete for some probe replies"]
                                if incomplete(probes.probes)
                                else []
                            ),
                        ],
                        "erased": draft.erased.model_copy(
                            update={"fts_rebuilt": hygiene.fts_rebuilt}
                        ),
                    }
                )
            )

    def recover(self) -> None:
        with self.store.maintenance():
            for draft in self.store.pending_receipts():
                # No plaintext token is persisted for a recovery after process loss.
                self._finish(draft, StorageScanTerms())

    def expire(self) -> None:
        with self.store.maintenance():
            self.recover()
            while due := self.store.due_retention(self._clock.now()):
                subject, target = due[0]
                self.execute(subject, dto.ForgetRequest(kind="retention", target=target))

    def leak_probe(self, request: dto.LeakProbeRequest) -> dto.LeakProbeResponse:
        self._beliefs.require_subject(request.subject, all_time=True)
        with self.store.maintenance():
            self.recover()
            if request.receipt_id is not None:
                receipt = self.store.receipt(request.receipt_id)
                if receipt is None or receipt.subject != request.subject:
                    raise ResourceNotFound("Forget receipt is unavailable for this subject")
                return receipt.leak_probe
            if self._probes is None:
                raise ResourceNotFound("The leak probe suite is unavailable")
            previous = self.store.latest_probe_receipt(request.subject)
            return self._probes.run(
                request.subject,
                previous=previous.leak_probe.probes if previous else (),
                receipt_id=previous.id if previous else None,
                storage_hits=previous.hygiene.storage_hits if previous else None,
            )

    def signing_key(self) -> dto.SigningKey:
        return self._signer.public_key

    def verify(self, request: dto.VerifyReceiptRequest) -> dto.VerifyReceiptResponse:
        receipt = request.receipt
        valid = receipt.signer == self.signing_key() and self._signer.verify(
            canonical_receipt(receipt),
            receipt.signature,
        )
        return dto.VerifyReceiptResponse(id=receipt.id, valid=valid)

    def restrict(self, subject: str, request: dto.RestrictRequest) -> dto.RestrictionResponse:
        self._beliefs.require_subject(subject, all_time=True)
        with self.store.transaction():
            return self.store.restrict(subject, request, self._clock.now())

    def lift(self, subject: str, id: str) -> dto.RestrictionResponse:
        with self.store.transaction():
            return self.store.lift(subject, id, self._clock.now())

    def consent(self, subject: str, id: str, request: dto.ConsentRequest) -> dto.ConsentResponse:
        with self.store.maintenance():
            self.recover()
            with self.store.transaction():
                result = self.store.consent(subject, id, allow=request.allow, now=self._clock.now())
                body = self._draft(
                    subject,
                    uuid4().hex,
                    dto.ForgetRequest(target=result.request.attribute),
                    dto.Tombstone(category=result.request.attribute, value_hmac=""),
                    dto.ErasureCounts(
                        events_shredded=0,
                        claims_deleted=int(not request.allow),
                        beliefs_revoked=0,
                        vectors_deleted=0,
                        summaries_shredded=0,
                        fts_rebuilt=False,
                        deks_destroyed=int(not request.allow),
                    ),
                )
                draft = body.model_copy(update={"operation": "consent"})
                if request.allow:
                    return result.model_copy(update={"receipt_id": self._sign(draft).id})
                self.store.save_receipt(draft)
            return result.model_copy(
                update={"receipt_id": self._finish(draft, StorageScanTerms()).id}
            )
