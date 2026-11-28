from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    MessageRole,
    ToolCall,
)

from agent_framework.core.state import AgentState, AgentStatus

from agent_framework.providers.mock import MockLLMProvider

from agent_framework.tools.registry import ToolRegistry
from agent_framework.tools.base import BaseTool
from agent_framework.tools.executor import ToolExecutor

from agent_framework.core.orchestrator import AgentOrchestrator

from agent_framework.safety.policy import SafetyPolicy, ToolAccessLevel
import json



# 1. Create a simple test tool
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


# 2. Simulate the LLM requesting a tool
tool_response = AgentResponse(
    message=AgentMessage(
        role=MessageRole.ASSISTANT,
        tool_calls=[
            ToolCall(
                id="call_001",
                name="echo",
                arguments={
                    "message": "Hello Agent Framework"
                },
            )
        ],
    ),
    finish_reason="tool_calls",
)


# 3. Simulate the LLM returning its final answer
final_response = AgentResponse(
    message=AgentMessage(
        role=MessageRole.ASSISTANT,
        content="The echo tool executed successfully.",
    ),
    finish_reason="stop",
)


# 4. Configure the mock LLM
provider = MockLLMProvider(
    responses=[
        tool_response,
        final_response,
    ]
)


# 5. Register our Python tool
registry = ToolRegistry()
registry.register(EchoTool())
executor = ToolExecutor( registry=registry, policy=SafetyPolicy())


# 6. Create initial agent state
state = AgentState()

state.add_message(
    AgentMessage(
        role=MessageRole.USER,
        content="Execute the echo tool with my message.",
    )
)


# 7. Create and run our agent
orchestrator = AgentOrchestrator(
    provider=provider,
    executor=executor,
    max_iterations=5,
)

result = orchestrator.run(state)


# 8. Validate execution
assert result.status == AgentStatus.COMPLETED
print("Actual iterations:", result.iteration)
print("Final status:", result.status)
print("Final answer:", result.final_answer)

for message in result.messages:
    print(
        message.role,
        message.content,
        message.tool_call_id
    )

assert result.iteration == 2
assert result.final_answer == "The echo tool executed successfully."

tool_messages = [
    message
    for message in result.messages
    if message.role == MessageRole.TOOL
]
tool_result = json.loads(tool_messages[0].content)

assert len(tool_messages) == 1
assert tool_messages[0].tool_call_id == "call_001"

assert tool_result["status"] == "succeeded"
assert tool_result["output"] == {
    "result": "Hello Agent Framework"
}
print("Agent Orchestrator test passed!")
print("Status:", result.status.value)
print("Iterations:", result.iteration)
print("Final answer:", result.final_answer)
print("Tool result:", tool_result)
