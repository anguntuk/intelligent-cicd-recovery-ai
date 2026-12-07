from agent_framework.core.orchestrator import AgentOrchestrator


def test_get_evidence_request_summary_keeps_safe_diagnostic_fields():
    summary = AgentOrchestrator._safe_request_summary(
        "get_evidence",
        {
            "evidence_id": "EV-000004",
            "field_path": "output.contents",
            "start_line": 10,
            "line_count": 40,
        },
    )
    assert summary == {
        "argument_names": ["evidence_id", "field_path", "line_count", "start_line"],
        "evidence_id": "EV-000004",
        "field_path": "output.contents",
        "start_line": 10,
        "line_count": 40,
    }


def test_search_request_summary_does_not_log_raw_query():
    summary = AgentOrchestrator._safe_request_summary(
        "search_repository", {"query": "possible-secret-value", "offset": 20}
    )
    assert summary["query_length"] == len("possible-secret-value")
    assert "query_fingerprint" in summary
    assert "possible-secret-value" not in str(summary)


def test_absolute_paths_are_not_written_to_request_summary():
    summary = AgentOrchestrator._safe_request_summary(
        "list_repository_files", {"relative_path": "/home/runner/work/repo/source"}
    )
    assert summary["relative_path"] == "provided_but_redacted_or_outside_relative_scope"


def test_repository_tool_summaries_include_effective_default_arguments():
    summary = AgentOrchestrator._safe_request_summary(
        "list_repository_files", {}
    )
    assert summary["relative_path"] == "."
    assert summary["offset"] == 0
    assert summary["page_size"] == 200

    search_summary = AgentOrchestrator._safe_request_summary(
        "search_repository", {"query": "runtime-config.json"}
    )
    assert search_summary["relative_path"] == "."
    assert search_summary["offset"] == 0
    assert search_summary["page_size"] == 100


def test_report_extraction_keeps_safe_request_and_error_diagnostics():
    import json

    from agent_framework.core.models import AgentMessage, MessageRole
    from agent_framework.core.state import AgentState
    from scripts.run_repository_agent import _extract_tool_results

    state = AgentState(
        messages=[
            AgentMessage(
                role=MessageRole.TOOL,
                name="get_evidence",
                tool_call_id="call-evidence",
                content=json.dumps(
                    {
                        "tool_call_id": "call-evidence",
                        "tool_name": "get_evidence",
                        "status": "rejected",
                        "request_summary": {
                            "evidence_id": "EV-000004",
                            "field_path": "output.absent",
                        },
                        "error": {
                            "type": "EvidenceFieldPathError",
                            "code": "evidence_field_path_not_found",
                            "category": "request_validation",
                            "message": "Requested evidence field is unavailable.",
                        },
                    }
                ),
            )
        ]
    )

    extracted = _extract_tool_results(state)
    assert len(extracted) == 1
    assert extracted[0]["request_summary"]["evidence_id"] == "EV-000004"
    assert extracted[0]["error"]["code"] == "evidence_field_path_not_found"
    assert extracted[0]["error"]["category"] == "request_validation"
