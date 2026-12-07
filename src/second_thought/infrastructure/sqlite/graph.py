"""Render a subject graph from its ledger prefix and belief snapshots."""

from collections.abc import Sequence
from datetime import datetime

from second_thought.application import dto
from second_thought.application.use_cases.read_beliefs import event_dto
from second_thought.domain.services.normalization import preferred_name_prefix
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, to_millis
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger
from second_thought.infrastructure.sqlite.operations import SQLiteOperations


def _supports(claim: dto.Claim, belief: dto.Belief) -> bool:
    if claim.attribute != belief.attribute:
        return False
    return claim.value == belief.value or (
        claim.attribute == "preferred_name"
        and isinstance(claim.value, str)
        and isinstance(belief.value, str)
        and preferred_name_prefix(belief.value, claim.value)
        and any(root.event_id == claim.event_id for root in belief.roots)
    )


def _compatible_names(left: dto.Claim | None, right: dto.Claim | None) -> bool:
    return (
        left is not None
        and right is not None
        and left.attribute == right.attribute == "preferred_name"
        and isinstance(left.value, str)
        and isinstance(right.value, str)
        and (
            preferred_name_prefix(left.value, right.value)
            or preferred_name_prefix(right.value, left.value)
        )
    )


def render_graph(  # noqa: PLR0913, PLR0917
    database: SQLiteDatabase,
    ledger: SQLiteLedger,
    operations: SQLiteOperations,
    subject: str,
    valid_at: datetime,
    tx_at: datetime,
    beliefs: Sequence[dto.Belief],
) -> dto.GraphResponse:
    events = [
        event_dto(event)
        for event in ledger.subject_events(subject, tx_at)
        if event.observed_at <= valid_at
    ]
    nodes: list[dto.GraphNodeData] = []
    claims = {}
    edges: set[tuple[str, dto.GraphEdgeType, str]] = set()
    for event in events:
        nodes.append(
            dto.GraphNodeData(
                id=event.id,
                type="event",
                label=event.channel,
                state=event.status,
                event=event,
            )
        )
        edges.update((event.id, "derived_from", parent) for parent in event.derived_from)
        for claim in ledger.claims_for(event.id, tx_at=tx_at):
            claims[claim.id] = claim
            nodes.append(
                dto.GraphNodeData(
                    id=claim.id,
                    type="claim",
                    label=claim.attribute,
                    state=claim.basis,
                    attribute=claim.attribute,
                    claim=claim,
                )
            )
            edges.add((event.id, "supports", claim.id))

    for belief in beliefs:
        nodes.append(
            dto.GraphNodeData(
                id=belief.id,
                type="belief",
                label=belief.attribute,
                state=belief.state,
                attribute=belief.attribute,
                belief=belief,
            )
        )
        edges.update(
            (claim.id, "supports", belief.id)
            for claim in claims.values()
            if _supports(claim, belief)
        )
        edges.update(
            (flag.event_id, "depends_on", belief.id)
            for flag in belief.flags
            if flag.code == "invalidation" and flag.event_id is not None
        )

    with database.connection() as connection:
        edges.update(
            (row["src"], "contradicts", row["dst"])
            for row in connection.execute(
                """SELECT g.src, g.dst, g.origin FROM graph_edges g
                JOIN claims c ON c.claim_id = g.src
                WHERE g.rel = 'contradicts' AND c.subject_id = ? AND c.recorded_at <= ?""",
                (subject, to_millis(tx_at)),
            )
            if row["origin"] != "explicit"
            or not _compatible_names(claims.get(row["src"]), claims.get(row["dst"]))
        )
        edges.update(
            (row[0], "derived_from", row[1])
            for row in connection.execute(
                """SELECT claim_id, premise_claim_id FROM claim_premises
                JOIN claims USING (claim_id)
                WHERE subject_id = ? AND recorded_at <= ?""",
                (subject, to_millis(tx_at)),
            )
        )

    for row in operations.actions(
        subject, dto.Agent.SECOND_THOUGHT, valid_at=valid_at, tx_at=tx_at
    ):
        action = row.action
        nodes.append(
            dto.GraphNodeData(
                id=action.id,
                type="action",
                label=action.kind,
                state=action.state,
                action=action,
            )
        )
        edges.update(
            (belief.id, "used_by", action.id)
            for belief in beliefs
            if belief.attribute in row.values and belief.value == row.values[belief.attribute]
        )

    ids = {node.id for node in nodes}
    return dto.GraphResponse(
        subject=subject,
        valid_at=valid_at,
        tx_at=tx_at,
        timeline=events,
        nodes=[dto.GraphNode(data=node) for node in nodes],
        edges=[
            dto.GraphEdge(
                data=dto.GraphEdgeData(
                    id=f"{source}/{relation}/{target}",
                    source=source,
                    type=relation,
                    target=target,
                )
            )
            for source, relation, target in sorted(edges)
            if source in ids and target in ids
        ],
    )
