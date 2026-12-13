import json
import subprocess
import sys
from pathlib import Path

import pytest

from second_thought.interfaces.http.app import create_app

ROOT = Path(__file__).resolve().parents[1]
OPERATIONS = {
    "/healthz": {"get"},
    "/readyz": {"get"},
    "/api/meta": {"get"},
    "/api/judge/session": {"post", "delete"},
    "/api/session/reset": {"post"},
    "/api/clock": {"post"},
    "/api/events": {"post"},
    "/api/events/batch": {"post"},
    "/api/chat/turn": {"post"},
    "/api/subjects/{id}/inspector": {"get"},
    "/api/subjects/{id}/beliefs/{attr}": {"get"},
    "/api/subjects/{id}/beliefs/{attr}/confirm": {"post"},
    "/api/subjects/{id}/beliefs/{attr}/correct": {"post"},
    "/api/subjects/{id}/forget/preview": {"post"},
    "/api/subjects/{id}/forget": {"post"},
    "/api/subjects/{id}/restrict": {"post"},
    "/api/subjects/{id}/restrict/{rid}": {"delete"},
    "/api/subjects/{id}/consent/{req}": {"post"},
    "/api/subjects/{id}/graph": {"get"},
    "/api/subjects/{id}/asof": {"get"},
    "/api/subjects/{id}/actions": {"get"},
    "/api/actions/{id}/resume": {"post"},
    "/api/actions/{id}/cancel": {"post"},
    "/api/verify/{tool}": {"post"},
    "/api/sor": {"get", "post"},
    "/api/receipts/{id}": {"get"},
    "/api/receipts/verify": {"post"},
    "/.well-known/second-thought-signing-key": {"get"},
    "/api/leak-probe": {"get", "post"},
    "/api/calibration": {"get"},
    "/api/eval/results": {"get"},
    "/api/judgments": {"get"},
}


def test_openapi_exposes_all_operations_with_typed_responses() -> None:
    schema = create_app(engine_mode="fake").openapi()
    paths = schema["paths"]
    assert {path: set(methods) for path, methods in paths.items()} == OPERATIONS
    for operations in paths.values():
        for method, operation in operations.items():
            success = operation["responses"]["200"]["content"]["application/json"]["schema"]
            assert "$ref" in success or "oneOf" in success
            if method == "post" and operation["operationId"] not in {
                "reset_session_api_session_reset_post",
                "resume_action_api_actions__id__resume_post",
                "cancel_action_api_actions__id__cancel_post",
            }:
                assert "application/json" in operation["requestBody"]["content"]

    definitions = schema["components"]["schemas"]
    assert set(definitions["BeliefState"]["enum"]) == {
        "KNOWN",
        "LIKELY",
        "UNSURE",
        "CONTESTED",
        "STALE",
        "SUPERSEDED",
        "REVOKED",
    }
    assert set(definitions["DecisionKind"]["enum"]) == {
        "ACT",
        "ACT_DESPITE_DOUBT",
        "ASK",
        "VERIFY",
        "ESCALATE",
        "REFUSE_PURPOSE",
    }
    assert set(definitions["ReliedOn"]["required"]) == {
        "attribute",
        "value",
        "state",
        "b",
        "d",
        "u",
        "a",
        "p",
        "mentions",
        "independent_roots",
        "roots",
        "freshness",
        "flags",
        "purpose_ok",
        "would_change_my_mind",
    }
    assert {
        "decision",
        "relied_on",
        "premise_checks",
        "branches",
        "outcome_invariant",
        "verification",
        "excluded",
        "llm",
    } <= set(definitions["RelianceReceipt"]["required"])


def test_committed_openapi_matches_current_schema() -> None:
    expected = (
        json.dumps(create_app().openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    )
    assert (ROOT / "openapi.json").read_text(encoding="utf-8") == expected, "Run make openapi"


def test_all_engine_routes_declare_typed_operation_conflicts() -> None:
    paths = create_app(engine_mode="unconfigured").openapi()["paths"]
    # Every engine operation can raise OperationConflict in the ledger slice.
    for path in paths.keys() - {"/healthz", "/readyz"}:
        for operation in paths[path].values():
            conflict = operation["responses"]["409"]
            assert conflict["content"]["application/json"]["schema"] == {
                "$ref": "#/components/schemas/ErrorResponse"
            }


def test_installed_cli_exports_identical_openapi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "openapi.json"
    monkeypatch.setenv("ENGINE", "unconfigured")
    for hash_seed in ("1", "2"):
        monkeypatch.setenv("PYTHONHASHSEED", hash_seed)
        result = subprocess.run(
            [Path(sys.executable).with_name("second-thought"), "export-openapi"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert output.read_bytes() == (ROOT / "openapi.json").read_bytes()
