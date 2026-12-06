"""Assign independence classes and preserve the time of the underlying evidence."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from second_thought.domain.model.registry import Registry, RootKind, ScopeKind

type Basis = Literal[
    "stated",
    "hearsay",
    "restated",
    "inferred",
    "intent",
    "system_record",
    "verified",
    "presupposed",
]
type Hedge = Literal["certain", "probable", "tentative"]
type Relation = Literal["summary_of", "relays", "writeback_of", "reply_to", "derived_from"]

SUMMARY_CHANNELS = frozenset({"summary", "agent_summary", "handoff_note"})
_AGENT_CHANNELS = SUMMARY_CHANNELS | {"agent_inference", "agent_reply"}
SYSTEM_CHANNELS = {
    "crm_import": "crm",
    "loyalty_import": "loyalty",
    "billing": "billing",
    "orders": "orders",
    "policy_doc": "policy",
    "lookup_crm": "crm",
    "lookup_loyalty": "loyalty",
    "lookup_policy": "policy",
}
_CHANNELS = (
    SUMMARY_CHANNELS
    | SYSTEM_CHANNELS.keys()
    | {
        "agent_inference",
        "agent_reply",
        "crm_sync",
        "crm_manual",
        "operator_note",
        "email",
        "voice",
        "whatsapp",
        "webchat",
        "verification",
        "confirmation",
        "correction",
        "lookup_bank",
    }
)
_ACTOR_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]*")


@dataclass(frozen=True, slots=True)
class Source:
    channel: str
    role: str
    actor: str | None
    verification: str

    @property
    def relation(self) -> Relation:
        if self.channel in SUMMARY_CHANNELS:
            return "summary_of"
        if self.channel == "crm_sync":
            return "writeback_of"
        if self.channel == "agent_reply":
            return "reply_to"
        if self.role == "operator":
            return "relays"
        return "derived_from"


def describe_source(channel: str, who: str, verification: str) -> Source:
    prefix, _, handle = who.partition(":")
    actor = handle if _ACTOR_ID.fullmatch(handle) else None
    if channel in {"verification", "lookup_bank"}:
        return Source(
            channel,
            "verification",
            "bank" if channel == "lookup_bank" else actor or "verification",
            verification,
        )
    if channel in _AGENT_CHANNELS or prefix == "agent" or who == "system:agent":
        kind = channel if channel in _AGENT_CHANNELS else "agent_reply"
        return Source(kind, "agent", None, verification)
    if channel == "crm_sync" or (channel == "crm_import" and who == "system:crm-integration"):
        return Source("crm_sync", "system", "crm", verification)
    if prefix == "operator" or channel in {"operator_note", "crm_manual"}:
        safe_channel = channel if channel in _CHANNELS else "operator_note"
        return Source(
            safe_channel, "operator", actor if prefix == "operator" else None, verification
        )
    if channel in SYSTEM_CHANNELS:
        return Source(channel, "system", SYSTEM_CHANNELS[channel], verification)
    safe_channel = channel if channel in _CHANNELS else "other"
    role = prefix if prefix in {"system", "third_party"} else "customer"
    return Source(safe_channel, role, None, verification)


@dataclass(frozen=True, slots=True)
class Provenance:
    root_id: str
    root_kind: RootKind
    basis: Basis
    source_type: str
    observed_at: datetime
    relay_chain: tuple[str, ...] = ()
    parent_claim_id: str | None = None


@dataclass(frozen=True, slots=True)
class ClaimSlot:
    attribute: str
    value_key: bytes
    scope_kind: ScopeKind
    polarity: Literal[-1, 1] = 1
    scope_ref: str | None = None


@dataclass(frozen=True, slots=True)
class ClaimOrigin:
    claim_id: str
    slot: ClaimSlot
    provenance: Provenance
    hedge: Hedge
    valid_from: datetime | None = None
    valid_from_hi: datetime | None = None
    valid_to: datetime | None = None


def basis_for(source: Source, proposed: Basis, *, linked: bool) -> Basis:
    if source.channel == "crm_sync" or source.channel in SUMMARY_CHANNELS:
        return "restated"
    if source.channel == "agent_inference":
        return "inferred"
    if source.role == "operator" and linked:
        return "hearsay"
    if source.role == "verification" or source.channel.startswith("lookup_"):
        return "verified"
    if proposed == "intent":
        return proposed
    defaults: dict[str, Basis] = {"system": "system_record", "third_party": "hearsay"}
    return defaults.get(source.role, proposed)


def strongest(claims: Sequence[ClaimOrigin], registry: Registry) -> ClaimOrigin | None:
    def strength(claim: ClaimOrigin) -> tuple[float, float, datetime, str]:
        origin = claim.provenance
        weight = registry.parameters.hedges[claim.hedge]
        for source in (origin.source_type, *origin.relay_chain):
            prior = registry.sources.get(source)
            weight *= prior.alpha / (prior.alpha + prior.beta) if prior else 0.5
        caps = registry.attributes[claim.slot.attribute].provenance_caps
        return (
            min(weight, caps.get(origin.root_kind, 1.0)),
            weight,
            origin.observed_at,
            claim.claim_id,
        )

    return max(claims, key=strength, default=None)


def provenance_for(  # noqa: PLR0913
    source: Source,
    *,
    event_id: str,
    subject: str,
    observed_at: datetime,
    basis: Basis,
    parent: ClaimOrigin | None,
) -> Provenance:
    if basis in {"restated", "inferred", "hearsay"} and parent is not None:
        origin = parent.provenance
        relay = {
            "restated": "crm_sync_relay" if source.channel == "crm_sync" else "summary_relay",
            "hearsay": "operator_relay",
            "inferred": "inference_rule",
        }[basis]
        return Provenance(
            origin.root_id,
            origin.root_kind,
            basis,
            origin.source_type,
            origin.observed_at,
            (*origin.relay_chain, relay),
            parent.claim_id,
        )
    if basis == "restated":
        relay = "crm_sync_relay" if source.channel == "crm_sync" else "summary_relay"
        return Provenance(f"derived:{event_id}", "derived", basis, relay, observed_at)
    if source.role == "operator" and basis != "hearsay":
        root = (
            f"op:{source.actor}"
            if source.actor is not None
            else (
                "crm_manual"
                if source.channel in {"crm_manual", "crm_import"}
                else f"derived:{event_id}"
            )
        )
        kind: RootKind = "derived" if root.startswith("derived:") else "op"
        return Provenance(
            root, kind, basis, "crm_manual" if root == "crm_manual" else "operator", observed_at
        )
    if source.role in {"system", "verification"} and source.actor is not None:
        kind = "verify" if source.role == "verification" else "sor"
        root = f"{kind}:{source.actor}"
        source_type = root
        if basis == "intent":
            source_type = "plan/official"
        elif source.channel == "policy_doc":
            source_type = "policy_doc"
        return Provenance(root, kind, basis, source_type, observed_at)
    if source.role in {"customer", "operator"}:
        source_type = (
            "plan/customer"
            if basis == "intent"
            else f"customer/{source.channel}/{source.verification}"
        )
        relays = ("operator_relay",) if source.role == "operator" else ()
        return Provenance(f"self:{subject}", "self", basis, source_type, observed_at, relays)
    return Provenance(f"derived:{event_id}", "derived", basis, "unattributed", observed_at)
