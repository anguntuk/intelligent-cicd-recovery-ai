
import time
import hashlib
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from agent_framework.core.evidence_store import EvidenceStoreRequestError
from agent_framework.core.models import (
    ToolCall,
    ToolDefinition,
    ToolExecutionResult,
    ToolExecutionStatus,
)

from agent_framework.safety.policy import SafetyPolicy, ToolAccessLevel
from agent_framework.safety.repository_access import redact_sensitive_text
from agent_framework.tools.audit import (
    AuditStatus,
    AuthorizationDecision,
    ToolAuditEvent,
    ToolAuditLogger,
)
from agent_framework.tools.registry import ToolRegistry


def safe_request_summary(tool_name: str, arguments: Any) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        return {"argument_names": []}

    argument_names = sorted(str(key) for key in arguments)
    summary: dict[str, Any] = {"argument_names": argument_names}

    if tool_name == "get_evidence":
        for key in ("evidence_id", "field_path", "start_line", "line_count"):
            if key in arguments:
                summary[key] = arguments[key]
        return summary

    if tool_name in {"list_repository_files", "search_repository"}:
        relative_path = arguments.get("relative_path", ".")
        if not isinstance(relative_path, str) or (
            relative_path != "." and (
                relative_path.startswith("/") or ".." in relative_path.replace("\\", "/").split("/")
            )
        ):
            relative_path = "provided_but_redacted_or_outside_relative_scope"
        summary["relative_path"] = relative_path
        summary["offset"] = arguments.get("offset", 0)
        summary["page_size"] = arguments.get(
            "page_size",
            200 if tool_name == "list_repository_files" else 100,
        )
        if tool_name == "search_repository" and "query" in arguments:
            query = str(arguments["query"])
            summary["query_length"] = len(query)
            summary["query_fingerprint"] = hashlib.sha256(
                query.encode("utf-8")
            ).hexdigest()[:16]
        return summary

    return summary


def _safe_tool_error_details(
    tool_name: str, exc: Exception
) -> tuple[str, str, str, str]:
    """Return (type, code, category, message) without exposing unsafe values."""
    if isinstance(exc, EvidenceStoreRequestError):
        return (
            type(exc).__name__,
            exc.error_code,
            exc.error_category,
            exc.public_message,
        )

    # jsonschema.ValidationError is intentionally handled without echoing the
    # rejected value; model-generated arguments may contain sensitive data.
    if isinstance(exc, ValidationError):
        field_path = ".".join(str(part) for part in exc.absolute_path)
        location = f" at '{field_path}'" if field_path else ""
        return (
            type(exc).__name__,
            "invalid_tool_arguments",
            "request_validation",
            (
                f"Invalid arguments{location} for tool '{tool_name}'. "
                "Check required fields and parameter types."
            ),
        )

    # InspectFileTool exposes controlled path/encoding errors. Redact before
    # returning the reason to the agent; do not echo arbitrary errors from
    # other tools.
    if tool_name == "inspect_file" and isinstance(exc, (ValueError, TypeError)):
        detail = redact_sensitive_text(str(exc)).strip()
        if detail:
            return (
                type(exc).__name__,
                "inspect_file_request_or_io_error",
                "repository_inspection",
                detail[:500],
            )

    return (
        type(exc).__name__,
        "unexpected_tool_execution_error",
        "tool_runtime",
        "Unexpected tool execution error. Check the diagnostic code and sanitized audit details.",
    )


class ToolExecutor:

    def __init__(
        self,
        registry: ToolRegistry,
        policy: SafetyPolicy,
        audit_logger: ToolAuditLogger | None = None,
    ):
        self.registry = registry
        self.policy = policy

        self.audit_logger = (
            audit_logger
            if audit_logger is not None
            else ToolAuditLogger()
        )

    def get_definitions(self) -> list[ToolDefinition]:
        return self.registry.get_definitions()

    def is_cacheable(self, tool_name: str) -> bool:
        """Return whether a tool explicitly permits per-investigation caching.

        Only deterministic, read-only tools should opt in. Unknown tools and
        tools with execution/write access are never cacheable.
        """
        try:
            tool = self.registry.get_tool(tool_name)
        except KeyError:
            return False
        return (
            tool.access_level == ToolAccessLevel.READ_ONLY
            and bool(getattr(tool, "cacheable", False))
        )

    def _record_event(
        self,
        tool_call: ToolCall,
        authorization: AuthorizationDecision,
        status: AuditStatus,
        start_time: float,
        access_level: str | None = None,
        arguments: Any = None,
        result: Any = None,
        error: Exception | None = None,
        error_code: str | None = None,
        error_category: str | None = None,
    ) -> None:

        argument_keys = (
            tuple(sorted(str(key) for key in arguments))
            if isinstance(arguments, dict)
            else ()
        )

        duration_ms = (
            time.perf_counter() - start_time
        ) * 1000

        event = ToolAuditEvent(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            authorization=authorization,
            status=status,
            duration_ms=round(duration_ms, 3),
            argument_keys=argument_keys,
            access_level=access_level,
            result_type=(
                type(result).__name__
                if result is not None
                else None
            ),
            error_type=(
                type(error).__name__
                if error is not None
                else None
            ),
            error_code=error_code,
            error_category=error_category,
        )

        self.audit_logger.record(event)

    def execute(self, tool_call: ToolCall) -> ToolExecutionResult:

        start_time = time.perf_counter()
        request_summary = safe_request_summary(tool_call.name, tool_call.arguments)

        authorization = AuthorizationDecision.NOT_CHECKED
        access_level = None
        arguments = tool_call.arguments

        # 1. Find the requested tool
        try:
            tool = self.registry.get_tool(tool_call.name)

        except KeyError as exc:

            self._record_event(
                tool_call=tool_call,
                authorization=authorization,
                status=AuditStatus.REJECTED,
                start_time=start_time,
                error=exc,
                error_code="tool_not_registered",
                error_category="tool_resolution",
            )

            return ToolExecutionResult(
                tool_call_id=tool_call.id,
                tool_name=tool_call.name,
                status=ToolExecutionStatus.REJECTED,
                request_summary=request_summary,
                error_type="ToolNotFoundError",
                error_message="Requested tool is not registered.",
                error_code="tool_not_registered",
                error_category="tool_resolution",
            )

        access_level = tool.access_level.value

        # 2. Check authorization
        try:
            self.policy.authorize(
                tool_name=tool.name,
                access_level=tool.access_level,
            )

        except PermissionError as exc:

            self._record_event(
                tool_call=tool_call,
                authorization=AuthorizationDecision.DENIED,
                status=AuditStatus.REJECTED,
                start_time=start_time,
                access_level=access_level,
                arguments=arguments,
                error=exc,
                error_code="tool_permission_denied",
                error_category="safety_policy",
            )

            return ToolExecutionResult(
                tool_call_id=tool_call.id,
                tool_name=tool_call.name,
                status=ToolExecutionStatus.REJECTED,
                request_summary=request_summary,
                error_type="PermissionError",
                error_message=(
                    "Operation is not permitted by the current safety policy."
                ),
                error_code="tool_permission_denied",
                error_category="safety_policy",
            )

        authorization = AuthorizationDecision.ALLOWED

        # 3. Validate and execute
        try:

            if not isinstance(arguments, dict):
                raise TypeError(
                    "Tool arguments must be a dictionary."
                )

            Draft202012Validator.check_schema(
                tool.parameters_schema
            )

            validator = Draft202012Validator(
                tool.parameters_schema
            )

            validator.validate(arguments)

            # 4. Execute the actual Python tool
            result = tool.execute(arguments)

        except Exception as exc:
            error_type, error_code, error_category, error_message = (
                _safe_tool_error_details(tool.name, exc)
            )
            is_evidence_request_error = isinstance(exc, EvidenceStoreRequestError)
            execution_status = (
                ToolExecutionStatus.REJECTED
                if is_evidence_request_error
                else ToolExecutionStatus.FAILED
            )
            audit_status = (
                AuditStatus.REJECTED
                if is_evidence_request_error
                else AuditStatus.FAILED
            )

            self._record_event(
                tool_call=tool_call,
                authorization=authorization,
                status=audit_status,
                start_time=start_time,
                access_level=access_level,
                arguments=arguments,
                error=exc,
                error_code=error_code,
                error_category=error_category,
            )

            return ToolExecutionResult(
                tool_call_id=tool_call.id,
                tool_name=tool_call.name,
                status=execution_status,
                request_summary=request_summary,
                error_type=error_type,
                error_message=error_message,
                error_code=error_code,
                error_category=error_category,
            )

        # 5. Record successful execution
        self._record_event(
            tool_call=tool_call,
            authorization=authorization,
            status=AuditStatus.SUCCEEDED,
            start_time=start_time,
            access_level=access_level,
            arguments=arguments,
            result=result,
        )

        return ToolExecutionResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            status=ToolExecutionStatus.SUCCEEDED,
            output=result,
            request_summary=request_summary,
        )
