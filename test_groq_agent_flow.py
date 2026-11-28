
import json
from collections import deque

from agent_framework.core.models import (
    AgentMessage,
    MessageRole,
    ToolCall,
    FinishReason,
)
from agent_framework.core.state import AgentState, AgentStatus
from agent_framework.core.orchestrator import AgentOrchestrator

from agent_framework.providers.groq_provider import GroqProvider

from agent_framework.tools.base import BaseTool
from agent_framework.tools.registry import ToolRegistry
from agent_framework.tools.executor import ToolExecutor

from agent_framework.safety.policy import (
    SafetyPolicy,
    ToolAccessLevel,
)


# --------------------------------------------------
# 1. Simulate Groq SDK responses
# --------------------------------------------------

class FakeSDKResponse:

    def __init__(self, payload):
        self.payload = payload

    def to_dict(self):
        return self.payload


class FakeCompletions:

    def __init__(self, responses):
        self.responses = deque(responses)
        self.requests = []

    def create(self, **kwargs):

        self.requests.append(kwargs)

        if not self.responses:
            raise RuntimeError("No fake responses remaining")

        return FakeSDKResponse(
            self.responses.popleft()
        )


class FakeChat:

    def __init__(self, responses):
        self.completions = FakeCompletions(responses)


class FakeGroqClient:

    def __init__(self, responses):
        self.chat = FakeChat(responses)


# --------------------------------------------------
# 2. Create our Python tool
# --------------------------------------------------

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

        return {
            "result": arguments["message"]
        }


# --------------------------------------------------
# 3. Prepare the first Groq response
#    The model requests a Python tool
# --------------------------------------------------

tool_response = {
    "choices": [
        {
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_001",
                        "type": "function",
                        "function": {
                            "name": "echo",
                            "arguments": json.dumps({
                                "message": "Hello from Groq"
                            }),
                        },
                    }
                ],
            },
            "finish_reason": "tool_calls",
        }
    ],
    "usage": {
        "prompt_tokens": 300,
        "completion_tokens": 50,
        "total_tokens": 350,
    },
}


# --------------------------------------------------
# 4. Prepare the second Groq response
#    The model returns its final answer
# --------------------------------------------------

final_response = {
    "choices": [
        {
            "message": {
                "role": "assistant",
                "content": (
                    "The echo tool successfully returned: "
                    "Hello from Groq."
                ),
                "tool_calls": None,
            },
            "finish_reason": "stop",
        }
    ],
    "usage": {
        "prompt_tokens": 500,
        "completion_tokens": 40,
        "total_tokens": 540,
    },
}


# --------------------------------------------------
# 5. Create fake Groq client and provider
# --------------------------------------------------

fake_client = FakeGroqClient(
    responses=[
        tool_response,
        final_response,
    ]
)

provider = GroqProvider(
    model="test-model",
    client=fake_client,
)


# --------------------------------------------------
# 6. Register our Python tool
# --------------------------------------------------

registry = ToolRegistry()

registry.register(EchoTool())


# --------------------------------------------------
# 7. Create executor with safety policy
# --------------------------------------------------

executor = ToolExecutor(
    registry=registry,
    policy=SafetyPolicy(),
)


# --------------------------------------------------
# 8. Create initial agent state
# --------------------------------------------------

state = AgentState()

state.add_message(
    AgentMessage(
        role=MessageRole.USER,
        content="Execute the echo tool with my message.",
    )
)


# --------------------------------------------------
# 9. Run the generic agent
# --------------------------------------------------

orchestrator = AgentOrchestrator(
    provider=provider,
    executor=executor,
    max_iterations=5,
)

result = orchestrator.run(state)


# --------------------------------------------------
# 10. Validate complete execution
# --------------------------------------------------

assert result.status == AgentStatus.COMPLETED

assert result.iteration == 2

assert result.final_answer == (
    "The echo tool successfully returned: Hello from Groq."
)

tool_messages = [
    message
    for message in result.messages
    if message.role == MessageRole.TOOL
]

assert len(tool_messages) == 1

tool_result = json.loads(tool_messages[0].content)

assert tool_result["status"] == "succeeded"

assert tool_result["output"] == {
    "result": "Hello from Groq"
}


# --------------------------------------------------
# 11. Verify Groq API requests
# --------------------------------------------------

requests = fake_client.chat.completions.requests

assert len(requests) == 2

# First request contains user message and tool definition
assert requests[0]["messages"][0]["role"] == "user"
assert requests[0]["tools"][0]["function"]["name"] == "echo"

# Second request contains tool-call and tool-result messages
second_messages = requests[1]["messages"]

assert [m["role"] for m in second_messages] == [
    "user",
    "assistant",
    "tool",
]

assert second_messages[2]["tool_call_id"] == "call_001"


# --------------------------------------------------
# 12. Verify audit event
# --------------------------------------------------

audit_events = executor.audit_logger.events

assert len(audit_events) == 1
assert audit_events[0].status.value == "succeeded"


print("Groq end-to-end agent test passed!")
print("Status:", result.status.value)
print("LLM interactions:", result.iteration)
print("Tools executed:", len(tool_messages))
print("Final answer:", result.final_answer)
print("Audit events:", len(audit_events))
