"""Browser-free requests for the native demo tour."""

import httpx
from pydantic import BaseModel

from second_thought.application import dto

STALE_ATTRIBUTES = {"delivery_address", "nearest_branch", "timezone", "currency"}
MODEL_REPLAY_MISS = "Replay fixture miss for"
INVALID_REPLAY_RESPONSE = "Invalid replay response for"
EMBEDDING_CACHE_MISS = "Embedding cache miss for"
PROBE_COUNT = 12
MIN_CONTROL = 8


class Segment(BaseModel):
    step: int


class Timeline(BaseModel):
    segments: list[Segment]

    def turn_ids(self) -> tuple[str, ...]:
        steps = tuple(dict.fromkeys(segment.step for segment in self.segments))
        if steps != (1, 2, 3, 4, 5, 6):
            raise ValueError("The autoplay timeline must visit all six tour steps in order")
        return tuple(f"T{step}" for step in steps[:3])


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def read[Response: BaseModel](response: httpx.Response, schema: type[Response]) -> Response:
    response.raise_for_status()
    return schema.model_validate_json(response.content)


def suggestion_request(suggestion: dto.ChatSuggestion) -> dto.ChatTurnRequest:
    return dto.ChatTurnRequest(
        **suggestion.model_dump(exclude={"id"}),
        agents=[dto.Agent.BASELINE, dto.Agent.SECOND_THOUGHT],
    )


def replay_problems(messages: list[str]) -> list[str]:
    return [
        message
        for message in messages
        if any(
            marker in message
            for marker in (MODEL_REPLAY_MISS, INVALID_REPLAY_RESPONSE, EMBEDDING_CACHE_MISS)
        )
    ]


def _graph(client: httpx.Client, endpoint: str, **params: str) -> dto.GraphResponse:
    return read(client.get(f"{endpoint}/graph", params=params), dto.GraphResponse)


def _assert_stale(graph: dto.GraphResponse, expected: set[str]) -> None:
    stale = {
        node.data.attribute
        for node in graph.nodes
        if node.data.type == "belief" and node.data.state == "STALE"
    }
    check(stale == expected, "The Why/as-of graph has the wrong stale beliefs")


def _cascade(client: httpx.Client, subject: str, turn: dto.TurnResult) -> None:
    check(turn.decision.kind == dto.DecisionKind.ASK, "T1 did not ask for the address")
    receipt = read(client.get(f"/api/receipts/{turn.receipt.id}"), dto.RelianceReceipt)
    check(receipt == turn.receipt, "The Why graph's receipt could not be retrieved")
    graph = _graph(client, f"/api/subjects/{subject}")
    _assert_stale(graph, STALE_ATTRIBUTES)
    check(
        any(
            node.data.action is not None
            and node.data.action.id == "D-1042"
            and node.data.action.state == dto.ActionState.PAUSED
            for node in graph.nodes
        ),
        "D-1042 was not paused in the Why graph",
    )


def _echo(client: httpx.Client, subject: str, turn: dto.TurnResult) -> None:
    check(turn.decision.kind == dto.DecisionKind.VERIFY, "T2 did not hold for verification")
    result = read(
        client.post(
            "/api/verify/lookup_loyalty",
            json={"subject": subject, "attribute": "loyalty_tier"},
        ),
        dto.VerifyResponse,
    )
    check(
        result.status == "verified"
        and result.record is not None
        and result.record.value == "Silver",
        "Loyalty verification did not return Silver",
    )


def _forget(client: httpx.Client, subject: str, turn: dto.TurnResult) -> None:
    if turn.forget_preview is None:
        raise AssertionError("T3 did not return a forget preview")
    receipt = read(
        client.post(
            f"/api/subjects/{subject}/forget",
            json=turn.forget_preview.request.model_dump(mode="json"),
        ),
        dto.ForgetResponse,
    ).receipt
    saved = read(client.get(f"/api/receipts/{receipt.id}"), dto.ForgetReceipt)
    check(saved == receipt and not receipt.synthetic, "The real forget receipt was not saved")
    verified = read(
        client.post("/api/receipts/verify", json={"receipt": saved.model_dump(mode="json")}),
        dto.VerifyReceiptResponse,
    )
    check(verified.valid, "The forget receipt signature is invalid")
    probe = receipt.leak_probe
    check(
        probe.total == PROBE_COUNT and probe.leaked == 0 and probe.positive_control >= MIN_CONTROL,
        "The forget receipt did not pass its leak probes",
    )


def _inspect_and_restrict(client: httpx.Client, endpoint: str) -> None:
    inspector = read(client.get(f"{endpoint}/inspector"), dto.InspectorResponse)
    check(bool(inspector.revoked), "The inspector did not show the forgotten memory")
    restriction = read(
        client.post(
            f"{endpoint}/restrict",
            json={"attribute": "usual_order", "purpose": "recommendations"},
        ),
        dto.RestrictionResponse,
    )
    check(restriction.active, "The restriction toggle did not apply")
    inspector = read(client.get(f"{endpoint}/inspector"), dto.InspectorResponse)
    check(
        restriction.restriction in inspector.restrictions,
        "The inspector did not show the restriction",
    )


def walk_tour(client: httpx.Client, timeline: Timeline) -> None:
    read(client.post("/api/session/reset"), dto.ResetResponse)
    meta = read(client.get("/api/meta"), dto.MetaResponse)
    check(meta.engine == "real" and meta.llm_mode == "replay", "The demo is not real replay")
    suggestions = {item.id: item for item in meta.suggestions}
    steps = (_cascade, _echo, _forget)
    for turn_id, do_step in zip(timeline.turn_ids(), steps, strict=True):
        request = suggestion_request(suggestions[turn_id])
        result = read(
            client.post("/api/chat/turn", json=request.model_dump(mode="json", exclude_none=True)),
            dto.ChatTurnResponse,
        )
        if result.second_thought is None:
            raise AssertionError(f"{turn_id} did not return a Second Thought answer")
        do_step(client, request.subject, result.second_thought)

    endpoint = f"/api/subjects/{suggestions['T1'].subject}"
    _inspect_and_restrict(client, endpoint)
    for day, expected in ((20, set()), (22, STALE_ATTRIBUTES)):
        instant = f"2026-11-{day}T09:00:00+03:00"
        _assert_stale(_graph(client, endpoint, valid_at=instant, tx_at=instant), expected)
    before_move = "2026-11-20T09:00:00+03:00"
    address = read(
        client.get(
            f"{endpoint}/asof",
            params={"attribute": "home_city", "valid_at": before_move, "tx_at": before_move},
        ),
        dto.AsOfResponse,
    )
    check(
        address.belief is not None
        and address.belief.value == "Riyadh"
        and address.belief.state == dto.BeliefState.KNOWN,
        "The November 20 snapshot did not show Riyadh as known",
    )

    results = read(client.get("/api/eval/results"), dto.EvalResultsResponse)
    check(any(suite.metrics for suite in results.suites), "No evaluation results were served")
