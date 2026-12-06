
import json

from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    FinishReason,
    MessageRole,
    ToolCall,
)
from agent_framework.core.state import AgentState, AgentStatus
from agent_framework.core.orchestrator import AgentOrchestrator

from agent_framework.providers.mock import MockLLMProvider
from agent_framework.tools.base import BaseTool
from agent_framework.tools.registry import ToolRegistry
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


class UppercaseTool(BaseTool):

    def __init__(self):
        super().__init__(
            name="uppercase",
            description="Converts a message to uppercase",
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
        return {"result": arguments["message"].upper()}


# 1. Configure the first LLM response with TWO tool calls
tool_response = AgentResponse(
    message=AgentMessage(
        role=MessageRole.ASSISTANT,
        tool_calls=[
            ToolCall(
                id="call_001",
                name="echo",
                arguments={"message": "hello agent"},
            ),
            ToolCall(
                id="call_002",
                name="uppercase",
                arguments={"message": "learning agentic ai"},
            ),
        ],
    ),
    finish_reason=FinishReason.TOOL_CALLS,
)


# 2. Configure the final LLM response
final_response = AgentResponse(
    message=AgentMessage(
        role=MessageRole.ASSISTANT,
        content="Both tools executed successfully.",
    ),
    finish_reason=FinishReason.STOP,
)


# 3. Configure mock provider
provider = MockLLMProvider(
    responses=[tool_response, final_response]
)


# 4. Register both tools
registry = ToolRegistry()
registry.register(EchoTool())
registry.register(UppercaseTool())


# 5. Create executor
executor = ToolExecutor(
    registry=registry,
    policy=SafetyPolicy(),
)


# 6. Create initial state
state = AgentState()

state.add_message(
    AgentMessage(
        role=MessageRole.USER,
        content="Execute both available tools.",
    )
)


# 7. Run orchestrator
orchestrator = AgentOrchestrator(
    provider=provider,
    executor=executor,
    max_iterations=5,
)

result = orchestrator.run(state)


# 8. Verify completion
assert result.status == AgentStatus.COMPLETED
assert result.iteration == 2

tool_messages = [
    message
    for message in result.messages
    if message.role == MessageRole.TOOL
]

assert len(tool_messages) == 2


# 9. Verify tool call IDs and results
results = {
    message.tool_call_id: json.loads(message.content)
    for message in tool_messages
}

assert results["call_001"]["output"] == {
    "result": "hello agent"
}

assert results["call_002"]["output"] == {
    "result": "LEARNING AGENTIC AI"
}

print("Multiple tool execution test passed!")
print("Agent status:", result.status.value)
print("LLM interactions:", result.iteration)
print("Tools executed:", len(tool_messages))

for message in tool_messages:
    print(message.tool_call_id, message.name, "succeeded")

print("Final answer:", result.final_answer)
