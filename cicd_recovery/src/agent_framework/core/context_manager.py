"""Evidence-preserving conversation compaction for provider requests.

The full AgentState transcript remains intact. This module builds a smaller
provider-facing view only when the provider rejects a request as too large or
when a prior compaction has been activated.
"""

from __future__ import annotations

import json
from typing import Iterable

from agent_framework.core.evidence_store import EvidenceStore
from agent_framework.core.models import AgentMessage, MessageRole


class ConversationContextManager:
    def __init__(self, evidence_store: EvidenceStore):
        self.evidence_store = evidence_store
        self._initial_failure_evidence_id: str | None = None

    @staticmethod
    def is_context_size_error(exc: Exception) -> bool:
        text = str(exc).casefold()
        status_code = getattr(exc, "status_code", None)
        # A 429 is a rate-limit response, not evidence that this prompt body
        # is intrinsically too large. Do not compact the investigation to
        # disguise a temporary or organization-level rate limit.
        if status_code == 429 or "429 too many requests" in text:
            return False
        return (
            "tokens per minute" in text
            or "request too large" in text
            or "request body too large" in text
            or "context_length_exceeded" in text
            or "maximum context length" in text
            or (status_code == 413 and "token" in text)
        )

    @staticmethod
    def _json_content(message: AgentMessage) -> dict | None:
        if not message.content:
            return None
        try:
            payload = json.loads(message.content)
        except (TypeError, json.JSONDecodeError):
            return None
        return payload if isinstance(payload, dict) else None

    @staticmethod
    def _compact_tool_result(payload: dict, strength: int) -> str:
        tool_name = payload.get("tool_name", "unknown")
        status = payload.get("status", "unknown")
        evidence_ref = payload.get("evidence_ref")
        output = payload.get("output")
        error = payload.get("error")
        pieces = [f"{tool_name}: status={status}"]
        if evidence_ref:
            pieces.append(f"evidence_id={evidence_ref}")
        if error:
            pieces.append(
                "error=" + json.dumps(error, ensure_ascii=False, default=str)[:350]
            )
        elif isinstance(output, dict):
            key_values = []
            for key in (
                "file_path", "directory", "query", "start_line", "end_line",
                "has_more", "next_start_line", "next_offset", "total_matches",
                "total_files", "count", "evidence_ref", "truncated",
                "evidence_id", "field_path", "total_lines",
            ):
                if key in output:
                    key_values.append(f"{key}={output[key]!r}")
            if key_values:
                pieces.append("; ".join(key_values))

            # get_evidence results contain the actual code/log excerpt the model
            # requested. Preserve a useful excerpt when compacting the transcript;
            # otherwise the finalization request would retain only its line numbers.
            retrieved_content = output.get("content")
            if isinstance(retrieved_content, str) and retrieved_content:
                content_limit = max(500, 2600 // max(1, strength))
                pieces.append(
                    "retrieved_evidence="
                    + retrieved_content[:content_limit]
                    + (" [excerpt shortened; original remains in evidence store]"
                       if len(retrieved_content) > content_limit else "")
                )

            records = output.get("records")
            if isinstance(records, list) and records:
                record_limit = max(3, 10 // max(1, strength))
                summaries = []
                for record in records[:record_limit]:
                    if isinstance(record, dict):
                        summaries.append(
                            f"{record.get('evidence_id', '?')} "
                            f"[{record.get('source', 'unknown')}] "
                            f"{record.get('summary', '')}"
                        )
                if summaries:
                    pieces.append("evidence_records=" + " | ".join(summaries))

            preview = output.get("preview")
            if preview:
                pieces.append("preview=" + str(preview))
        elif output is not None:
            pieces.append("output=" + str(output))
        limit = max(600, 2800 // max(1, strength))
        return " | ".join(pieces)[:limit]

    @staticmethod
    def _tool_call_summary(message: AgentMessage, strength: int) -> list[str]:
        summaries = []
        for call in message.tool_calls:
            arguments = json.dumps(
                call.arguments,
                sort_keys=True,
                ensure_ascii=False,
                default=str,
            )
            limit = max(100, 700 // max(1, strength))
            summaries.append(
                f"Requested {call.name}({arguments[:limit]}) [call_id={call.id}]"
            )
        return summaries

    def compact_messages(
        self,
        messages: Iterable[AgentMessage],
        strength: int = 1,
    ) -> list[AgentMessage]:
        """Collapse prior turns into an evidence index without deleting evidence."""
        if strength < 1:
            raise ValueError("strength must be at least 1")

        items = list(messages)
        if not items:
            return []

        system_message = next(
            (message for message in items if message.role == MessageRole.SYSTEM),
            None,
        )
        first_user = next(
            (message for message in items if message.role == MessageRole.USER),
            None,
        )
        kept_ids = {id(message) for message in (system_message, first_user) if message}

        # Keep full initial failure context in the per-run evidence store so a
        # compacted prompt can still refer back to it without losing the source.
        if first_user and self._initial_failure_evidence_id is None:
            self._initial_failure_evidence_id = self.evidence_store.add(
                source="initial_failure_context",
                value=first_user.content or "",
                summary="Original CI/CD failure context supplied to the investigation agent.",
            )

        activity: list[str] = []
        additional_user_messages: list[str] = []
        for message in items:
            if id(message) in kept_ids:
                continue
            if message.role == MessageRole.ASSISTANT:
                activity.extend(self._tool_call_summary(message, strength))
                if message.content and not message.tool_calls:
                    activity.append(
                        "Prior assistant response: "
                        + message.content[: max(100, 500 // strength)]
                    )
            elif message.role == MessageRole.TOOL:
                payload = self._json_content(message)
                if payload is not None:
                    activity.append(self._compact_tool_result(payload, strength))
                else:
                    activity.append(
                        f"{message.name or 'tool'} result: "
                        + (message.content or "")[: max(100, 500 // strength)]
                    )
            elif message.role == MessageRole.USER and message.content:
                additional_user_messages.append(message.content)

        # Keep the latest evidence summaries in the prompt. The complete index
        # remains available through list_evidence and every record through
        # get_evidence, both scoped to this investigation.
        recent_count = max(5, 30 // strength)
        recent_activity = activity[-recent_count:]
        omitted_count = max(0, len(activity) - len(recent_activity))

        summary_lines = [
            "The earlier conversation was compacted to fit the provider request.",
            "The complete sanitized outputs remain in this run's evidence store.",
            "Use list_evidence to browse all records and get_evidence to read any record in line pages.",
            f"Initial failure context evidence_id={self._initial_failure_evidence_id}.",
        ]
        if omitted_count:
            summary_lines.append(
                f"{omitted_count} earlier activity item(s) are not repeated here; "
                "their full evidence remains retrievable from the evidence index."
            )
        summary_lines.extend(recent_activity)
        if additional_user_messages:
            latest_instructions = additional_user_messages[-2:]
            summary_lines.append("Recent investigation instructions:")
            summary_lines.extend(text[: max(150, 700 // strength)] for text in latest_instructions)

        result: list[AgentMessage] = []
        if system_message:
            result.append(system_message)
        if first_user:
            original_content = first_user.content or ""
            # Only replace very large initial context after the first compaction
            # level; full source is always available via get_evidence.
            if strength >= 2 and len(original_content) > 2000:
                preview_size = max(1000, 3500 // strength)
                compacted_user = (
                    original_content[:preview_size]
                    + "\n\n[Initial context shortened in this provider request. "
                    + f"Retrieve the full text with get_evidence(evidence_id='"
                    + self._initial_failure_evidence_id
                    + "').]"
                )
                result.append(
                    AgentMessage(role=MessageRole.USER, content=compacted_user)
                )
            else:
                result.append(first_user)
        result.append(
            AgentMessage(
                role=MessageRole.USER,
                content="Investigation context and evidence index:\n" + "\n".join(summary_lines),
            )
        )
        return result


    def final_continuation_messages(
        self,
        messages: Iterable[AgentMessage],
        continuation_text: str,
        strength: int = 0,
    ) -> list[AgentMessage]:
        """Build a compact final-answer continuation prompt without tool access."""
        items = list(messages)
        if strength > 0:
            base = self.compact_messages(items, strength=strength)
        else:
            system_message = next(
                (message for message in items if message.role == MessageRole.SYSTEM),
                None,
            )
            first_user = next(
                (message for message in items if message.role == MessageRole.USER),
                None,
            )
            base = [message for message in (system_message, first_user) if message]
        # A continuation needs only the end of the previous text to avoid
        # restarting mid-sentence. The caller retains and assembles every part.
        suffix = continuation_text[-1800:]
        base.append(
            AgentMessage(
                role=MessageRole.USER,
                content=(
                    "Continue the final investigation report. Do not repeat the "
                    "following text; continue directly after it:\n\n" + suffix
                ),
            )
        )
        return base

    @staticmethod
    def estimate_message_chars(messages: Iterable[AgentMessage]) -> int:
        total = 0
        for message in messages:
            total += len(message.content or "")
            for call in message.tool_calls:
                total += len(call.name) + len(
                    json.dumps(call.arguments, ensure_ascii=False, default=str)
                )
        return total
