from second_thought.domain.services.forget_plan import (
    DecisionLinks,
    Evidence,
    ForgetGraph,
    plan_forget,
)


def test_forget_closure_keeps_independent_evidence_and_reaches_operational_records() -> None:
    plan = plan_forget(
        ForgetGraph(
            claims={
                "root": Evidence("direct", "name", True, frozenset()),
                "mixed-sibling": Evidence("direct", "language", True, frozenset()),
                "echo": Evidence("echo-message", "name", False, frozenset({"root"})),
                "derived": Evidence("unlinked-inference", "preference", False, frozenset({"echo"})),
                "independent": Evidence("summary", "name", True, frozenset({"root"})),
            },
            event_parents={"summary": frozenset({"direct"})},
            belief_claims={
                "name-belief": frozenset({"root", "echo", "independent"}),
                "preference-belief": frozenset({"derived"}),
                "language-belief": frozenset({"mixed-sibling"}),
            },
            decisions={
                "decision": DecisionLinks("turn", "reply", frozenset({"name-belief"})),
            },
            action_beliefs={"action": frozenset({"preference-belief"})},
            judgment_events={"judgment": frozenset({"reply"})},
            projection_inputs={"language-belief": frozenset({"root"})},
        ),
        direct_events=frozenset({"direct"}),
        direct_claims=frozenset({"root"}),
    )
    assert plan.events == {"direct", "echo-message", "summary", "unlinked-inference", "reply"}
    assert plan.claims == {"root", "echo", "derived"}
    assert plan.redacted_siblings == {"mixed-sibling", "independent"}
    assert plan.beliefs == {"name-belief", "preference-belief", "language-belief"}
    assert plan.recomputed == {"name-belief", "language-belief"}
    assert plan.decisions == {"decision"}
    assert plan.actions == {"action"}
    assert plan.judgments == {"judgment"}
