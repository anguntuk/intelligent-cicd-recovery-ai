
import time
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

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


def _safe_tool_error_message(tool_name: str, exc: Exception) -> str:
    """Expose actionable, sanitized errors for repository inspection tools."""

    # jsonschema.ValidationError is intentionally handled without echoing the
    # rejected value; model-generated arguments may contain sensitive data.
    if isinstance(exc, ValidationError):
        field_path = ".".join(str(part) for part in exc.absolute_path)
        location = f" at '{field_path}'" if field_path else ""
        return (
            f"Invalid arguments{location} for tool '{tool_name}'. "
            "Check required fields and parameter types."
        )

    # InspectFileTool raises controlled ValueError/TypeError messages for
    # expected path, encoding and pagination problems. Redact before returning
    # the reason to the agent; never expose arbitrary exception strings from
    # other tools.
    if tool_name == "inspect_file" and isinstance(exc, (ValueError, TypeError)):
        detail = redact_sensitive_text(str(exc)).strip()
        if detail:
            return detail[:500]

    return "Unexpected tool execution error. Check sanitized diagnostics."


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
        )

        self.audit_logger.record(event)

    def execute(self, tool_call: ToolCall) -> ToolExecutionResult:

        start_time = time.perf_counter()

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
            )

            return ToolExecutionResult(
                tool_call_id=tool_call.id,
                tool_name=tool_call.name,
                status=ToolExecutionStatus.REJECTED,
                error_type="ToolNotFoundError",
                error_message="Requested tool is not registered.",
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
            )

            return ToolExecutionResult(
                tool_call_id=tool_call.id,
                tool_name=tool_call.name,
                status=ToolExecutionStatus.REJECTED,
                error_type="PermissionError",
                error_message=(
                    "Operation is not permitted by the current safety policy."
                ),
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

            self._record_event(
                tool_call=tool_call,
                authorization=authorization,
                status=AuditStatus.FAILED,
                start_time=start_time,
                access_level=access_level,
                arguments=arguments,
                error=exc,
            )

            return ToolExecutionResult(
                tool_call_id=tool_call.id,
                tool_name=tool_call.name,
                status=ToolExecutionStatus.FAILED,
                error_type=type(exc).__name__,
                error_message=_safe_tool_error_message(tool.name, exc),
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
        )
