import json

from agent_framework.core.evidence_store import (
    EvidenceFieldIndexError,
    EvidenceFieldPathError,
    EvidenceNotFoundError,
    EvidencePaginationError,
    EvidenceStore,
)
from agent_framework.core.models import ToolCall, ToolExecutionStatus
from agent_framework.safety.policy import SafetyPolicy
from agent_framework.tools.evidence_tools import GetEvidenceTool
from agent_framework.tools.executor import ToolExecutor
from agent_framework.tools.registry import ToolRegistry


def make_executor(store: EvidenceStore) -> ToolExecutor:
    registry = ToolRegistry()
    registry.register(GetEvidenceTool(store))
    return ToolExecutor(registry=registry, policy=SafetyPolicy())


def test_evidence_store_uses_typed_safe_errors():
    store = EvidenceStore()
    evidence_id = store.add(
        "inspect_file",
        {"output": {"contents": "one\ntwo", "items": ["zero", "one"]}},
    )

    try:
        store.get_page("EV-999999")
    except EvidenceNotFoundError as exc:
        assert exc.error_code == "evidence_not_found"
        assert "list_evidence" in str(exc)
    else:
        raise AssertionError("Expected EvidenceNotFoundError")

    try:
        store.get_page(evidence_id, field_path="output.missing")
    except EvidenceFieldPathError as exc:
        assert exc.error_code == "evidence_field_path_not_found"
        assert "field_path" in str(exc)
    else:
        raise AssertionError("Expected EvidenceFieldPathError")

    try:
        store.get_page(evidence_id, field_path="output.items.9")
    except EvidenceFieldIndexError as exc:
        assert exc.error_code == "evidence_field_index_out_of_range"
    else:
        raise AssertionError("Expected EvidenceFieldIndexError")

    try:
        store.get_page(evidence_id, start_line=0)
    except EvidencePaginationError as exc:
        assert exc.error_code == "invalid_evidence_pagination"
    else:
        raise AssertionError("Expected EvidencePaginationError")


def test_executor_reports_invalid_evidence_reference_as_request_rejection():
    store = EvidenceStore()
    executor = make_executor(store)

    result = executor.execute(
        ToolCall(
            id="get-missing-evidence",
            name="get_evidence",
            arguments={"evidence_id": "EV-999999"},
        )
    )

    payload = result.to_dict()
    assert result.status == ToolExecutionStatus.REJECTED
    assert payload["error"]["type"] == "EvidenceNotFoundError"
    assert payload["error"]["code"] == "evidence_not_found"
    assert payload["error"]["category"] == "request_validation"
    assert "list_evidence" in payload["error"]["message"]


def test_executor_reports_invalid_field_path_without_exposing_evidence_content():
    store = EvidenceStore()
    evidence_id = store.add(
        "inspect_file",
        {"output": {"contents": "private-content-should-not-be-in-error"}},
    )
    executor = make_executor(store)

    result = executor.execute(
        ToolCall(
            id="get-bad-field",
            name="get_evidence",
            arguments={"evidence_id": evidence_id, "field_path": "output.absent"},
        )
    )

    payload = result.to_dict()
    assert result.status == ToolExecutionStatus.REJECTED
    assert payload["error"]["code"] == "evidence_field_path_not_found"
    assert "private-content-should-not-be-in-error" not in payload["error"]["message"]


def test_tool_result_error_has_stable_diagnostic_fields():
    store = EvidenceStore()
    executor = make_executor(store)
    payload = executor.execute(
        ToolCall("bad-evidence", "get_evidence", {"evidence_id": "EV-999999"})
    ).to_dict()

    assert set(payload["error"]) == {"type", "message", "code", "category"}
