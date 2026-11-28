from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    FinishReason,
    MessageRole,
)

from agent_framework.providers.mock import MockLLMProvider


# Prepare three responses
responses = []

for number in range(1, 4):
    responses.append(
        AgentResponse(
            message=AgentMessage(
                role=MessageRole.ASSISTANT,
                content=f"Response {number}",
            ),
            finish_reason=FinishReason.STOP,
        )
    )


# Initialize our provider
provider = MockLLMProvider(responses=responses)


# Request three responses
for number in range(1, 4):

    response = provider.generate_response(
        messages=[]
    )

    print(response.message.content)


# Verify queue is empty
assert len(provider._responses) == 0

print("Mock provider queue test passed!")