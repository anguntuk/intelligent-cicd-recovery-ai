"""Read-only tools for browsing full evidence retained during this run."""

from __future__ import annotations

from typing import Any

from agent_framework.core.evidence_store import EvidenceStore
from agent_framework.safety.policy import ToolAccessLevel
from agent_framework.tools.base import BaseTool


class ListEvidenceTool(BaseTool):
    def __init__(self, evidence_store: EvidenceStore):
        self._store = evidence_store
        super().__init__(
            name="list_evidence",
            description=(
                "List the evidence records collected during this investigation. "
                "Use offset and page_size to browse the complete evidence index. "
                "This does not access other workflow runs or repositories."
            ),
            parameters_schema={
                "type": "object",
                "properties": {
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "Zero-based index offset; defaults to 0.",
                    },
                    "page_size": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Number of evidence records in this page; defaults to 25.",
                    },
                },
                "additionalProperties": False,
            },
            access_level=ToolAccessLevel.READ_ONLY,
            cacheable=False,
        )

    def execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._store.list_page(
            offset=arguments.get("offset", 0),
            page_size=arguments.get("page_size", 25),
        )


class GetEvidenceTool(BaseTool):
    def __init__(self, evidence_store: EvidenceStore):
        self._store = evidence_store
        super().__init__(
            name="get_evidence",
            description=(
                "Read the full original sanitized result of a prior tool call or "
                "the initial failure context. Use evidence_id from a tool result "
                "or list_evidence. For nested large text values, set field_path "
                "(for example output.contents). Results are line-paginated; use "
                "next_start_line until has_more is false."
            ),
            parameters_schema={
                "type": "object",
                "properties": {
                    "evidence_id": {"type": "string", "minLength": 1},
                    "start_line": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "One-based first line; defaults to 1.",
                    },
                    "line_count": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Number of lines in this response page; defaults to 80.",
                    },
                    "field_path": {
                        "type": "string",
                        "minLength": 1,
                        "description": (
                            "Optional dotted path to a nested value, such as "
                            "output.contents. Numeric path segments can select list items."
                        ),
                    },
                },
                "required": ["evidence_id"],
                "additionalProperties": False,
            },
            access_level=ToolAccessLevel.READ_ONLY,
            cacheable=False,
        )

    def execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._store.get_page(
            evidence_id=arguments["evidence_id"],
            start_line=arguments.get("start_line", 1),
            line_count=arguments.get("line_count", 80),
            field_path=arguments.get("field_path"),
        )
