import json

from pathlib import Path

from agent_framework.tools.audit import (
    ToolAuditEvent,
    ToolAuditLogger,
    AuditStatus,
    AuthorizationDecision,
)


log_path = Path("reports/test-tool-audit.jsonl")

logger = ToolAuditLogger(log_path)

event = ToolAuditEvent(
    tool_call_id="call_100",
    tool_name="inspect_file",
    authorization=AuthorizationDecision.ALLOWED,
    status=AuditStatus.SUCCEEDED,
    duration_ms=10.5,
    argument_keys=("file_path",),
    access_level="read_only",
    result_type="dict",
)

logger.record(event)

with log_path.open(encoding="utf-8") as file:
    stored_event = json.loads(file.readline())

assert stored_event["tool_name"] == "inspect_file"
assert stored_event["status"] == "succeeded"
assert stored_event["authorization"] == "allowed"

print("Persistent audit test passed!")
print("Audit file:", log_path)