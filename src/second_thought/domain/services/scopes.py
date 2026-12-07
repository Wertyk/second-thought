"""Match evidence to the subject or reference selected by a request."""

from second_thought.domain.model.registry import ScopeKind


def scope_matches(
    kind: ScopeKind, ref: str | None, *, subject: str, requested_ref: str | None
) -> bool:
    if kind == "self":
        return ref is None or ref == subject
    # Account evidence may belong to the subject's default account.
    return ref == requested_ref and (kind == "account" or ref is not None)
