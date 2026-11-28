from agent_framework.core.models import (
    ToolExecutionResult,
    ToolExecutionStatus,
)


# Test successful execution
success = ToolExecutionResult(
    tool_call_id="call_001",
    tool_name="uppercase",
    status=ToolExecutionStatus.SUCCEEDED,
    output={"result": "HELLO"},
)

assert success.to_dict()["status"] == "succeeded"
assert success.to_dict()["output"] == {"result": "HELLO"}


# Test rejected execution
rejected = ToolExecutionResult(
    tool_call_id="call_002",
    tool_name="apply_patch",
    status=ToolExecutionStatus.REJECTED,
    error_type="PermissionError",
    error_message="Write operation is not permitted",
)

assert rejected.to_dict()["status"] == "rejected"
assert rejected.to_dict()["error"]["type"] == "PermissionError"


# Test failed execution
failed = ToolExecutionResult(
    tool_call_id="call_003",
    tool_name="uppercase",
    status=ToolExecutionStatus.FAILED,
    error_type="ValidationError",
    error_message="Invalid message argument",
)

assert failed.to_dict()["status"] == "failed"
assert failed.to_dict()["output"] is None


print("Tool Execution Result tests passed!")

print("Success:", success.to_dict())
print("Rejected:", rejected.to_dict())
print("Failed:", failed.to_dict())