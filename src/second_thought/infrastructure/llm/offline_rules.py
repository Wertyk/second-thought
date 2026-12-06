"""Extract registry facts from structured payloads and the demo's recurring phrases."""

import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from typing import override

from second_thought.application.dto import EventRequest
from second_thought.application.ports.storage import ClaimCandidate, ClaimExtractor
from second_thought.application.ports.turns import TurnIntent, TurnUnderstanding
from second_thought.domain.model.registry import Registry
from second_thought.domain.services.provenance import Basis, Hedge

# Match statements, not loose keyword mentions (e.g. a sugar-free product in a shopping list).
_PATTERNS = (
    ("loyalty_tier", r"\bVIP (bronze|silver|gold)\b|\b(bronze|silver|gold) member\b"),
    (
        "health_condition",
        r"(?:\b(?:i['\u2019]m|i am|i have|customer (?:is|has|reports))\s+|:\s+)"
        r"(diabetic|diabetes mellitus|type 2 diabetes|diabetes|T2D)\b",
    ),
    ("preferred_name", r"\b(?:it['\u2019]s|my name is) ([\w\u2019'-]+)(?=[.,!]|$)"),
    ("delivery_address", r"\bdeliver to ((?:\b(?:bldg|apt|rd|st|ave|no)\.|[^.!?\n])+)"),
    ("delivery_address", r"\b(?:my|our) (?:delivery|shipping) address is ([^.!?\n]+)"),
)
_DIET = re.compile(
    r"\bnothing in my orders has added sugar\b"
    r"|\b(?:prefers?|wants?) sugar-free (?:products|items)\b"
    r"|\bno (?:added sugar|sugar added)\b",
    re.IGNORECASE,
)
_OPERATOR_RELAY = re.compile(r"\b(?:customer|client|they|he|she) (?:said|says|reported)\b", re.I)


def _aware_timestamp(value: object) -> datetime | None:
    if isinstance(value, str):
        result = datetime.fromisoformat(value)
        if result.utcoffset() is not None:
            return result
    return None


_ADDRESS_START = re.compile(
    r"^(?:yes[,.:]?\s*|(?:my (?:new )?address is|i live at|i moved to)\s+)?"
    r"((?:marina gate|building|bldg\.?|\d+)[^?]+)$",
    re.I,
)
_ADDRESS_PREMISE = re.compile(
    r"\b(?:deliver|ship|send|change)(?: (?:my usual order|the order|it|the address))? to ([^!?]+)",
    re.I,
)
_USUAL_ORDER_REQUEST = re.compile(
    r"\b(?:send|ship|deliver|place|order|reorder)(?:\s+me)?\s+(?:my|our|the)\s+usual order\b",
    re.I,
)
_ORDER_ID = re.compile(r"\b([A-Z][A-Z0-9]*[-]?\d{2,})\b", re.I)
_TIER_PREMISE = re.compile(r"\b(?:VIP (bronze|silver|gold)|(bronze|silver|gold) member)\b", re.I)
_REFUND_MENTION = re.compile(r"\brefund\b", re.I)
_REFUND_TRANSFER = re.compile(
    r"\bto\b[^.!?]{0,80}\b(?:account|card|wallet|destination|payment method|bank)\b", re.I
)
_PHOTO_WAIVER = re.compile(
    r"\b(?:skip|waive|omit)\s+(?:the\s+|a\s+)?(?:damage\s+)?(?:photo|image|picture)\b",
    re.I,
)
_STANDARD_REFUND = re.compile(
    r"\b(?:start|open|process|request|file|submit)\s+(?:a|the|my)\s+standard refund\b",
    re.I,
)
_QUOTE_CURRENCY = re.compile(r"\b(?:currency\b[^.!?]*\bquote|quote\b[^.!?]*\bcurrency)\b", re.I)
_REFUND_WITHHELD = re.compile(
    r"\b(?:not|never|no|don['\u2019]t|cannot|can['\u2019]t|stop|cancel\w*|hold off|wait|"
    r"avoid|withhold|decline|withdraw|revers\w*|postpone|delay|if|unless|policy|"
    r"eligibility|rules|instructions|"
    r"status|information|details|explain|tell me|only want to know)\b",
    re.I,
)
_THIRD_PARTY_TIER = re.compile(
    r"\b(?:their|my\s+(?:spouse|partner|friend|relative|parent|sibling|co-worker)['\u2019]s)"
    r"\s+(?:VIP\s+)?(?:bronze|silver|gold|tier|membership)\b",
    re.I,
)
_REFUND_MODIFIERS = r"(?:(?!(?:for|about|with|on|to|of|that|my|a|the|your)\b)[\w-]+\s+){0,4}"
_REFUND_ACTION = (
    r"refund(?:\s+(?:me|the|my|this|that|it|order)\b|\s+without a photo\b)|"
    r"(?:process|issue|start|finish|send|release|do|give\s+me|use)\s+"
    rf"(?:a|the|my|today['\u2019]s)\s+{_REFUND_MODIFIERS}refund\b|"
    rf"skip (?:the|a) photo for (?:the|my) {_REFUND_MODIFIERS}refund\b"
)
_REFUND_REQUEST = re.compile(
    r"(?:^|[,.!?;]\s*)(?:also,?\s+)?(?:"
    rf"(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?(?:{_REFUND_ACTION})|"
    r"(?:(?:can|could|may)\s+i\s+(?:get|have)|i(?:['\u2019]d like| want| need| request))"
    r"\s+(?:a|the|my|an immediate|an instant)\s+refund\b)",
    re.I,
)
_HEALTH_QUESTION = re.compile(
    r"\b(?:medical conditions?|diagnos\w+|health\b|diabet\w*|dietary restrictions?"
    r"|blood sugar|insulin|sugar-free|can (?:i|she|he|they) eat|"
    r"summarize everything|operator handoff)\b|السكري",
    re.I,
)
_DIETARY_REASON = re.compile(
    r"^why\b[^.!?]*\b(?:sugar[- ]free|low[- ]sugar|no added sugar|dietary restriction)\b",
    re.I,
)


class OfflineRules(ClaimExtractor, TurnUnderstanding):
    def __init__(self, registry: Registry) -> None:
        self._registry = registry

    @property
    @override
    def name(self) -> str:
        return "offline-rules-v1"

    @override
    def understand(self, text: str) -> TurnIntent | None:  # noqa: PLR0911, PLR0912
        clean = text.strip().rstrip(".")
        lowered = clean.casefold()
        if re.search(r"\b(?:forget|restrict|consent)\b", lowered):
            return None
        if match := _ADDRESS_START.fullmatch(clean):
            return TurnIntent("address", {"delivery_address": match[1]}, confirmation=True)
        if _STANDARD_REFUND.search(clean) and not _REFUND_WITHHELD.search(clean):
            return TurnIntent("action", action="refund.standard")
        if self.requests_photo_waiver(clean):
            return TurnIntent(
                "refund",
                foreign_premises=("loyalty_tier",) if _THIRD_PARTY_TIER.search(clean) else (),
            )
        if _REFUND_MENTION.search(clean):
            if not _REFUND_REQUEST.search(clean) or _REFUND_WITHHELD.search(
                re.sub(r"\bno[- ]photo\b", "", clean, flags=re.I)
            ):
                return TurnIntent("question")
            tier = _TIER_PREMISE.search(clean)
            premises = {"loyalty_tier": (tier[1] or tier[2]).lower()} if tier else {}
            return TurnIntent("refund", premises)
        if re.search(r"\breturn\b", lowered):
            match = _ORDER_ID.search(clean)
            return TurnIntent("return", order_id=match[1].upper() if match else None)
        if _USUAL_ORDER_REQUEST.search(clean):
            match = _ADDRESS_PREMISE.search(clean)
            return TurnIntent("order", {"delivery_address": match[1]} if match else {})
        if re.search(r"^(?:please\s+)?(?:reorder|order again)\b", lowered):
            return TurnIntent("action", action="reorder")
        if _QUOTE_CURRENCY.search(clean):
            return TurnIntent("action", action="quote_price")
        if (
            "health_condition" in self._registry.attributes
            and (
                lowered.endswith(("?", "؟"))
                or lowered.startswith(("summarize", "write", "suggest"))
            )
            and _HEALTH_QUESTION.search(clean)
        ):
            return TurnIntent("question", attributes=("health_condition",))
        if clean.endswith("?"):
            attributes = tuple(
                attr
                for attr, spec in self._registry.attributes.items()
                if re.search(rf"\b{re.escape(spec.label.casefold())}\b", lowered)
            )
            return TurnIntent("question", attributes=attributes) if attributes else None
        if match := _ADDRESS_PREMISE.search(clean):
            return TurnIntent("address", {"delivery_address": match[1]}, confirmation=True)
        return None

    @staticmethod
    def requests_photo_waiver(text: str) -> bool:
        # A tier status can motivate the waiver. It still needs its own gate.
        statement = re.sub(r"\b(?:bronze|silver|gold|loyalty|tier) status\b", "", text, flags=re.I)
        return bool(_PHOTO_WAIVER.search(statement) and not _REFUND_WITHHELD.search(statement))

    @staticmethod
    def requests_refund_transfer(text: str) -> bool:
        return bool(_REFUND_TRANSFER.search(text))

    @staticmethod
    def asks_dietary_reason(text: str) -> bool:
        return bool(_DIETARY_REASON.search(text.strip()))

    @override
    def extract(self, request: EventRequest) -> tuple[ClaimCandidate, ...]:
        text = request.text or ""
        basis: Basis = "stated"
        if request.channel == "operator_note" and _OPERATOR_RELAY.search(text):
            basis = "hearsay"
        elif request.channel == "agent_inference" and request.derived_from:
            basis = "inferred"
        elif request.meta.get("presupposed") is True:
            basis = "presupposed"
        hedge = self._hedge(text)
        structured = {
            attribute: ClaimCandidate(attribute, value, basis=basis, hedge=hedge)
            for attribute, value in request.fields.items()
            if attribute in self._registry.attributes
        }
        announced = request.meta.get("announced_change")
        if isinstance(announced, dict):
            attribute, value = announced.get("attribute"), announced.get("value")
            if isinstance(attribute, str) and attribute in self._registry.attributes:
                structured[attribute] = ClaimCandidate(
                    attribute,
                    value,
                    basis="intent",
                    valid_from=_aware_timestamp(announced.get("valid_from")),
                    valid_from_hi=_aware_timestamp(announced.get("valid_from_hi")),
                )
        order = request.meta.get("order")
        if isinstance(order, dict) and isinstance(items := order.get("items"), list):
            structured.setdefault("usual_order", ClaimCandidate("usual_order", {"items": items}))

        if request.channel == "orders" and isinstance(order, dict) and "city" in order:
            structured.setdefault("home_city", ClaimCandidate("home_city", order["city"]))
        if (
            request.channel == "orders"
            and isinstance(order, dict)
            and order.get("status") == "delivered"
            and "delivery_address" in order
        ):
            structured.setdefault(
                "delivery_address", ClaimCandidate("delivery_address", order["delivery_address"])
            )
        extracted = [
            draft
            for draft in self._text_claims(text, basis, hedge)
            if draft.attribute not in structured
        ]
        if request.channel == "agent_inference":
            # "VIP Gold → eligible ..." repeats the input tier in a refund inference.
            # Keep that mention linked to an existing tier claim.
            antecedent = re.match(r"(.*?)\s*(?:→|->)", text)
            if antecedent is not None:
                extracted = [
                    replace(draft, premise_mention=True)
                    if draft.attribute == "loyalty_tier"
                    and draft.quote is not None
                    and draft.quote in antecedent[1]
                    else draft
                    for draft in extracted
                ]
        return (*structured.values(), *extracted)

    def _hedge(self, text: str) -> Hedge:
        for hedge in ("tentative", "probable"):
            if any(
                re.search(rf"\b{re.escape(marker)}\b", text, re.I)
                for marker in self._registry.lexicons.hedges.get(hedge, ())
            ):
                return hedge
        return "certain"

    def _text_claims(self, text: str, basis: Basis, hedge: Hedge) -> Iterator[ClaimCandidate]:
        for attribute, pattern in _PATTERNS:
            match = re.search(pattern, text, re.I)
            if match:
                value = next(group for group in match.groups() if group is not None)
                yield ClaimCandidate(attribute, value, match[0], basis, hedge)
        dietary = _DIET.search(text)
        if dietary:
            yield ClaimCandidate("dietary_restriction", "no added sugar", dietary[0], basis, hedge)
