import json


from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    FinishReason,
    MessageRole,
    ToolCall,
)
from agent_framework.core.state import AgentState, AgentStatus
from agent_framework.providers.mock import MockLLMProvider
from agent_framework.tools.base import BaseTool
from agent_framework.tools.registry import ToolRegistry
from agent_framework.tools.executor import ToolExecutor
from agent_framework.safety.policy import (
    SafetyPolicy,
    ToolAccessLevel,
)

from agent_framework.core.orchestrator import AgentOrchestrator

class FailingTool(BaseTool):

    def __init__(self):
        super().__init__(
            name="failing_tool",
            description="Simulates a diagnostic failure",
            parameters_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            access_level=ToolAccessLevel.READ_ONLY,
        )

    def execute(self, arguments):
        raise ValueError("Simulated diagnostic failure")


# 1. Prepare mock LLM responses
tool_response = AgentResponse(
    message=AgentMessage(
        role=MessageRole.ASSISTANT,
        tool_calls=[
            ToolCall(
                id="call_001",
                name="failing_tool",
                arguments={},
            )
        ],
    ),
    finish_reason=FinishReason.TOOL_CALLS,
)

final_response = AgentResponse(
    message=AgentMessage(
        role=MessageRole.ASSISTANT,
        content="The diagnostic tool failed. Further investigation is required.",
    ),
    finish_reason=FinishReason.STOP,
)

# 2. Configure provider
provider = MockLLMProvider(
    responses=[tool_response, final_response]
)

# 3. Register tool
registry = ToolRegistry()
registry.register(FailingTool())

# 4. Configure executor
executor = ToolExecutor(
    registry=registry,
    policy=SafetyPolicy(),
)

# 5. Create state
state = AgentState()

state.add_message(
    AgentMessage(
        role=MessageRole.USER,
        content="Investigate the application failure."
    )
)

# 6. Run agent
orchestrator = AgentOrchestrator(
    provider=provider,
    executor=executor,
    max_iterations=5,
)

result = orchestrator.run(state)

# 7. Verify execution
assert result.status == AgentStatus.COMPLETED
assert result.iteration == 2

# 8. Inspect the messages sent to the second LLM interaction
tool_messages = [
    message
    for message in provider.last_messages
    if message.role == MessageRole.TOOL
]

assert len(tool_messages) == 1

tool_result = json.loads(tool_messages[0].content)

assert tool_result["status"] == "failed"
assert tool_result["error"]["type"] == "ValueError"
assert tool_result["output"] is None

print("Tool failure handling test passed!")
print("Agent status:", result.status.value)
print("Iterations:", result.iteration)
print("Tool status:", tool_result["status"])
print("Error type:", tool_result["error"]["type"])
print("Final answer:", result.final_answer)