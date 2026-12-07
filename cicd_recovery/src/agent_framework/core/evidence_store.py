"""Per-investigation in-memory evidence storage for large tool outputs.

Evidence is retained only for the lifetime of one agent run. It is not written
into the repository, a database, or the Knowledge Manager.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from typing import Any


class EvidenceStoreRequestError(ValueError):
    """Base class for safe, model-correctable evidence retrieval requests."""

    error_code = "invalid_evidence_request"
    error_category = "request_validation"
    public_message = "The evidence request is invalid. Check the evidence ID and retrieval parameters."

    def __str__(self) -> str:
        return self.public_message


class EvidenceNotFoundError(EvidenceStoreRequestError):
    error_code = "evidence_not_found"
    public_message = (
        "The requested evidence ID is not available in this investigation. "
        "Call list_evidence and use an ID from the returned records."
    )


class EvidenceFieldPathError(EvidenceStoreRequestError):
    error_code = "evidence_field_path_not_found"
    public_message = (
        "The requested field_path is not present in this evidence record. "
        "Call list_evidence for the record summary, omit field_path to inspect the full result, "
        "or use a field path supported by the stored result."
    )


class EvidenceFieldIndexError(EvidenceStoreRequestError):
    error_code = "evidence_field_index_out_of_range"
    public_message = (
        "The requested list index is outside the selected evidence field. "
        "Inspect the parent field or choose an index shown in the evidence."
    )


class EvidencePaginationError(EvidenceStoreRequestError):
    error_code = "invalid_evidence_pagination"
    public_message = (
        "Evidence pagination parameters are invalid. start_line must be at least 1 "
        "and line_count must be a positive integer."
    )


@dataclass(frozen=True)
class EvidenceRecord:
    evidence_id: str
    source: str
    summary: str
    serialized_content: str
    line_count: int
    value: Any


class EvidenceStore:
    """Keep full sanitized evidence while allowing the LLM to fetch pages."""

    def __init__(self) -> None:
        self._records: dict[str, EvidenceRecord] = {}
        self._sequence = 0

    @staticmethod
    def _serialize(value: Any) -> str:
        return json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            default=str,
        )

    @staticmethod
    def _summary(source: str, value: Any) -> str:
        if isinstance(value, dict):
            keys = list(value.keys())
            details = []
            for key in (
                "status", "tool_name", "file_path", "directory",
                "query", "start_line", "end_line", "has_more",
                "next_start_line", "next_offset", "total_matches",
                "total_files", "count",
            ):
                if key in value:
                    details.append(f"{key}={value[key]!r}")
            return (
                f"{source}: object with keys {keys[:12]}"
                + (f"; {', '.join(details)}" if details else "")
            )[:900]
        if isinstance(value, list):
            return f"{source}: list containing {len(value)} item(s)"
        text = str(value)
        return f"{source}: {text[:600]}" if text else f"{source}: empty result"

    def add(self, source: str, value: Any, summary: str | None = None) -> str:
        self._sequence += 1
        evidence_id = f"EV-{self._sequence:06d}"
        snapshot = copy.deepcopy(value)
        serialized = self._serialize(snapshot)
        lines = serialized.splitlines() or [""]
        record = EvidenceRecord(
            evidence_id=evidence_id,
            source=source,
            summary=summary or self._summary(source, value),
            serialized_content=serialized,
            line_count=len(lines),
            value=snapshot,
        )
        self._records[evidence_id] = record
        return evidence_id

    def list_page(self, offset: int = 0, page_size: int = 25) -> dict[str, Any]:
        if type(offset) is not int or offset < 0:
            raise EvidencePaginationError()
        if type(page_size) is not int or page_size < 1:
            raise EvidencePaginationError()

        records = list(self._records.values())
        selected = records[offset : offset + page_size]
        next_offset = offset + len(selected)
        return {
            "records": [
                {
                    "evidence_id": record.evidence_id,
                    "source": record.source,
                    "summary": record.summary,
                    "line_count": record.line_count,
                }
                for record in selected
            ],
            "total_records": len(records),
            "offset": offset,
            "next_offset": next_offset if next_offset < len(records) else None,
            "has_more": next_offset < len(records),
        }

    def get_page(
        self,
        evidence_id: str,
        start_line: int = 1,
        line_count: int = 80,
        field_path: str | None = None,
    ) -> dict[str, Any]:
        if type(start_line) is not int or start_line < 1:
            raise EvidencePaginationError()
        if type(line_count) is not int or line_count < 1:
            raise EvidencePaginationError()

        record = self._records.get(evidence_id)
        if record is None:
            raise EvidenceNotFoundError()

        selected_value: Any = record.value
        if field_path:
            for part in field_path.split("."):
                if isinstance(selected_value, dict) and part in selected_value:
                    selected_value = selected_value[part]
                elif isinstance(selected_value, list) and part.isdigit():
                    index = int(part)
                    if index >= len(selected_value):
                        raise EvidenceFieldIndexError()
                    selected_value = selected_value[index]
                else:
                    raise EvidenceFieldPathError()

        if field_path and isinstance(selected_value, str):
            selected_content = selected_value
        elif field_path:
            selected_content = self._serialize(selected_value)
        elif isinstance(record.value, str):
            selected_content = record.value
        else:
            # Use the immutable serialized snapshot so later presentation
            # truncation cannot alter the evidence returned to the agent.
            selected_content = record.serialized_content
        lines = selected_content.splitlines() or [""]
        total_lines = len(lines)
        start_index = start_line - 1
        selected = lines[start_index : start_index + line_count]
        end_line = start_index + len(selected)
        has_more = end_line < len(lines)
        return {
            "evidence_id": record.evidence_id,
            "source": record.source,
            "summary": record.summary,
            "field_path": field_path,
            "start_line": start_line,
            "end_line": end_line if selected else None,
            "total_lines": total_lines,
            "has_more": has_more,
            "next_start_line": end_line + 1 if has_more else None,
            "content": "\n".join(selected),
        }

    def get_record(self, evidence_id: str) -> EvidenceRecord | None:
        return self._records.get(evidence_id)

    def iter_records(self) -> tuple[EvidenceRecord, ...]:
        """Return a stable, read-only snapshot of records in insertion order."""
        return tuple(self._records.values())

    @property
    def count(self) -> int:
        return len(self._records)
