
from jsonschema import ValidationError

from agent_framework.core.models import (
    ToolCall,
    ToolExecutionStatus,
)
from agent_framework.safety.policy import (
    SafetyPolicy,
    ToolAccessLevel,
)
from agent_framework.tools.base import BaseTool
from agent_framework.tools.registry import ToolRegistry
from agent_framework.tools.executor import ToolExecutor
from jsonschema import ValidationError

from agent_framework.tools.audit import (
    AuditStatus,
    AuthorizationDecision,
    ToolAuditLogger,
)

from agent_framework.core.models import ToolCall
from agent_framework.safety.policy import (
    SafetyPolicy,
    ToolAccessLevel,
)
from agent_framework.tools.executor import ToolExecutor

# Create the audit logger
audit_logger = ToolAuditLogger()

# Create the read-only policy
policy = SafetyPolicy()

# Create the tool registry and register tools
registry = ToolRegistry()

# Create the executor
executor = ToolExecutor(
    registry=registry,
    policy=policy,
    audit_logger=audit_logger,
)

class UppercaseTool(BaseTool):

    def __init__(self):
        super().__init__(
            name="uppercase",
            description="Convert a message to uppercase",
            parameters_schema={
                "type": "object",
                "properties": {
                    "message": {"type": "string"}
                },
                "required": ["message"],
                "additionalProperties": False,
            },
            access_level=ToolAccessLevel.READ_ONLY,
        )

    def execute(self, arguments):
        return {
            "result": arguments["message"].upper()
        }


class WriteProbeTool(BaseTool):

    def __init__(self):
        super().__init__(
            name="write_probe",
            description="Simulates a file write",
            parameters_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            access_level=ToolAccessLevel.WRITE,
        )
        self.executed = False

    def execute(self, arguments):
        self.executed = True
        return {"result": "Write executed"}


# 1. Register tools

uppercase = UppercaseTool()
write_tool = WriteProbeTool()

registry.register(uppercase)
registry.register(write_tool)


# TEST 1: Successful execution
success = executor.execute(
    ToolCall(
        id="call_001",
        name="uppercase",
        arguments={"message": "hello agent"},
    )
)

assert success.status == ToolExecutionStatus.SUCCEEDED
assert success.output == {"result": "HELLO AGENT"}

print("Successful execution passed")


# TEST 2: Invalid arguments
failed = executor.execute(
    ToolCall(
        id="call_002",
        name="uppercase",
        arguments={"message": 123},
    )
)

assert failed.status == ToolExecutionStatus.FAILED
assert failed.error_type == "ValidationError"

print("Invalid argument handling passed")


# TEST 3: Unauthorized operation
rejected = executor.execute(
    ToolCall(
        id="call_003",
        name="write_probe",
        arguments={},
    )
)

assert rejected.status == ToolExecutionStatus.REJECTED
assert rejected.error_type == "PermissionError"

assert write_tool.executed is False

print("Unauthorized operation handling passed")


# TEST 4: Unknown tool
unknown = executor.execute(
    ToolCall(
        id="call_004",
        name="unknown_tool",
        arguments={},
    )
)

assert unknown.status == ToolExecutionStatus.REJECTED
assert unknown.error_type == "ToolNotFoundError"

print("Unknown tool handling passed")


# TEST 5: Verify audit records
events = audit_logger.events

assert len(events) == 4

assert events[0].status == AuditStatus.SUCCEEDED
assert events[1].status == AuditStatus.FAILED
assert events[2].authorization == AuthorizationDecision.DENIED
assert events[2].status == AuditStatus.REJECTED
assert events[3].status == AuditStatus.REJECTED

print("Audit verification passed")

for event in events:
    print(
        event.tool_name,
        event.authorization.value,
        event.status.value,
    )

print("All structured execution tests passed!")