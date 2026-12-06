from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    FinishReason,
    MessageRole,
    ToolCall,
)

from agent_framework.core.state import (
    AgentState,
    AgentStatus,
)

from agent_framework.core.orchestrator import AgentOrchestrator
from agent_framework.providers.mock import MockLLMProvider
from agent_framework.tools.registry import ToolRegistry
from agent_framework.tools.base import BaseTool
from agent_framework.tools.executor import ToolExecutor
from agent_framework.safety.policy import (
    SafetyPolicy, 
    ToolAccessLevel,
)

class EchoTool(BaseTool):

    def __init__(self):
        super().__init__(
            name="echo",
            description="Returns the supplied message",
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
        return {"result": arguments["message"]}




# Two responses that continuously request a tool
responses = [
    AgentResponse(
        message=AgentMessage(
            role=MessageRole.ASSISTANT,
            tool_calls=[
                ToolCall(
                    id=f"call_{i}",
                    name="echo",
                    arguments={"message": "Investigate further"},
                )
            ],
        ),
        finish_reason=FinishReason.TOOL_CALLS,
    )
    for i in range(1, 3)
]


provider = MockLLMProvider(responses=responses)

registry = ToolRegistry()
registry.register(EchoTool())

executor = ToolExecutor(
    registry=registry,
    policy=SafetyPolicy(),
)

state = AgentState()

state.add_message(
    AgentMessage(
        role=MessageRole.USER,
        content="Investigate the application failure."
    )
)

orchestrator = AgentOrchestrator(
    provider=provider,
    executor=executor,
    max_iterations=2,
)

result = orchestrator.run(state)


# Verify iteration limit
assert result.iteration == 2

# Agent should stop without a final answer
assert result.status == AgentStatus.STOPPED
assert result.final_answer is None

assert result.stop_reason == "Maximum iterations reached: 2"

# Both tools should have executed
tool_messages = [
    message
    for message in result.messages
    if message.role == MessageRole.TOOL
]

assert len(tool_messages) == 2

print("Iteration limit test passed!")
print("Status:", result.status.value)
print("Iterations:", result.iteration)
print("Tools executed:", len(tool_messages))
print("Stop reason:", result.stop_reason)