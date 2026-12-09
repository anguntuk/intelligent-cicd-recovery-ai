from agent_framework.core.models import ToolDefinition
from agent_framework.tools.profiles import ToolProfileSelector


def test_core_profile_omits_evidence_tools_until_large_evidence_exists():
    definitions = [
        ToolDefinition("list_repository_files", "List files", {}),
        ToolDefinition("inspect_file", "Read file", {}),
        ToolDefinition("list_evidence", "List evidence", {}),
        ToolDefinition("get_evidence", "Get evidence", {}),
    ]
    selector = ToolProfileSelector()

    core, core_name = selector.select(definitions, evidence_tools_enabled=False)
    expanded, expanded_name = selector.select(definitions, evidence_tools_enabled=True)

    assert {item.name for item in core} == {"list_repository_files", "inspect_file"}
    assert core_name == "core_investigation"
    assert len(expanded) == 4
    assert expanded_name == "investigation_with_evidence"
