from agent_framework.safety.policy import (
    SafetyPolicy,
    ToolAccessLevel,
)


policy = SafetyPolicy()

# Test 1: Read-only tool should be permitted
policy.authorize(
    "inspect_file",
    ToolAccessLevel.READ_ONLY,
)

print("Read-only tool authorized")


# Test 2: Write tool should be rejected
try:
    policy.authorize(
        "apply_patch",
        ToolAccessLevel.WRITE,
    )

except PermissionError as exc:
    print("Write tool blocked:", exc)


# Test 3: Unknown tool classification should be rejected
try:
    policy.authorize(
        "unclassified_tool",
        ToolAccessLevel.UNKNOWN,
    )

except PermissionError as exc:
    print("Unknown tool blocked:", exc)


print("Safety policy tests completed!")