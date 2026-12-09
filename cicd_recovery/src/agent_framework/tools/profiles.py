"""Select the smallest safe tool-definition profile for each request stage."""

from __future__ import annotations

from collections.abc import Sequence

from agent_framework.core.models import ToolDefinition


class ToolProfileSelector:
    """Keep evidence-retrieval schemas out of requests until they are useful."""

    EVIDENCE_TOOL_NAMES = frozenset({"list_evidence", "get_evidence"})

    def select(
        self,
        definitions: Sequence[ToolDefinition],
        *,
        evidence_tools_enabled: bool,
    ) -> tuple[list[ToolDefinition], str]:
        if evidence_tools_enabled:
            return list(definitions), "investigation_with_evidence"
        selected = [
            definition
            for definition in definitions
            if definition.name not in self.EVIDENCE_TOOL_NAMES
        ]
        return selected, "core_investigation"
