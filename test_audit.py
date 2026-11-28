from agent_framework.tools.audit import (
    AuditStatus,
    AuthorizationDecision,
    ToolAuditEvent,
    ToolAuditLogger,
)


logger = ToolAuditLogger()

event = ToolAuditEvent(
    tool_call_id="call_001",
    tool_name="uppercase",
    authorization=AuthorizationDecision.ALLOWED,
    status=AuditStatus.SUCCEEDED,
    access_level="read_only",
    argument_keys=("message",),
    result_type="dict",
    duration_ms=5.2,
)

logger.record(event)


assert len(logger.events) == 1

recorded = logger.events[0]

assert recorded.tool_name == "uppercase"
assert recorded.status == AuditStatus.SUCCEEDED
assert recorded.authorization == AuthorizationDecision.ALLOWED

print("Audit Logger test passed!")
print("Tool:", recorded.tool_name)
print("Authorization:", recorded.authorization.value)
print("Status:", recorded.status.value)
print("Event ID:", recorded.event_id)