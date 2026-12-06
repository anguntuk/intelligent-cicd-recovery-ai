
from agent_framework.core.models import (
    AgentMessage,
    MessageRole,
    ToolDefinition,
    FinishReason,
)

from agent_framework.providers.groq_provider import (
    GroqProvider,
)


# Simulates the SDK completion response
class FakeSDKResponse:

    def __init__(self, payload):
        self.payload = payload

    def to_dict(self):
        return self.payload


# Simulates client.chat.completions
class FakeCompletions:

    def __init__(self, response):
        self.response = response
        self.last_request = None

    def create(self, **kwargs):
        self.last_request = kwargs
        return FakeSDKResponse(self.response)


# Simulates the Groq chat object
class FakeChat:

    def __init__(self, response):
        self.completions = FakeCompletions(response)


# Simulates the Groq client
class FakeGroqClient:

    def __init__(self, response):
        self.chat = FakeChat(response)


# 1. Prepare a simulated Groq response
fake_response = {
    "choices": [
        {
            "message": {
                "role": "assistant",
                "content": "The frontend configuration is missing.",
                "tool_calls": None,
            },
            "finish_reason": "stop",
        }
    ],
    "usage": {
        "prompt_tokens": 500,
        "completion_tokens": 100,
        "total_tokens": 600,
    },
}


# 2. Create the fake client
fake_client = FakeGroqClient(fake_response)


# 3. Inject it into our GroqProvider
provider = GroqProvider(
    model="test-model",
    client=fake_client,
)


# 4. Prepare the generic agent message
messages = [
    AgentMessage(
        role=MessageRole.USER,
        content="Investigate frontend build failure.",
    )
]


# 5. Prepare an available tool
tools = [
    ToolDefinition(
        name="inspect_file",
        description="Read a repository file",
        parameters={
            "type": "object",
            "properties": {
                "file_path": {"type": "string"}
            },
            "required": ["file_path"],
            "additionalProperties": False,
        },
    )
]


# 6. Invoke our provider
response = provider.generate_response(
    messages=messages,
    tools=tools,
)


# 7. Verify response normalization
assert response.message.role == MessageRole.ASSISTANT

assert response.message.content == (
    "The frontend configuration is missing."
)

assert response.finish_reason == FinishReason.STOP

assert response.usage.input_tokens == 500
assert response.usage.output_tokens == 100
assert response.usage.total_tokens == 600


# 8. Verify the API request
request = fake_client.chat.completions.last_request

assert request["model"] == "test-model"
assert request["max_completion_tokens"] == 4096
assert request["messages"][0]["role"] == "user"

assert request["tools"][0]["function"]["name"] == "inspect_file"
assert request["tool_choice"] == "auto"


print("GroqProvider integration test passed!")
print("Model:", request["model"])
print("Tools supplied:", len(request["tools"]))
print("Finish reason:", response.finish_reason.value)
print("Final answer:", response.message.content)
print("Token usage:", response.usage)


def test_groq_provider_adapts_per_response_budget_to_explicit_tpm_error():
    provider = GroqProvider(
        model="openai/gpt-oss-120b",
        client=fake_client,
        max_completion_tokens=4096,
    )
    error = RuntimeError(
        "Request too large for model on tokens per minute (TPM): "
        "Limit 8,000, Requested 8,657"
    )

    adjustment = provider.adapt_completion_budget_for_error(error)

    assert adjustment is not None
    assert adjustment["limit"] == 8000
    assert adjustment["requested"] == 8657
    assert adjustment["previous_completion_tokens"] == 4096
    assert adjustment["new_completion_tokens"] < 4096
    assert provider.max_completion_tokens == adjustment["new_completion_tokens"]


def test_groq_provider_does_not_adapt_for_non_tpm_errors():
    provider = GroqProvider(
        model="openai/gpt-oss-120b",
        client=fake_client,
        max_completion_tokens=4096,
    )

    assert provider.adapt_completion_budget_for_error(
        RuntimeError("413 Request Entity Too Large: request body too large")
    ) is None
    assert provider.max_completion_tokens == 4096


def test_groq_provider_does_not_treat_http_429_as_tpm_payload_budget_error():
    class RateLimitError(RuntimeError):
        status_code = 429

    provider = GroqProvider(
        model="openai/gpt-oss-120b",
        client=fake_client,
        max_completion_tokens=4096,
    )
    assert provider.adapt_completion_budget_for_error(
        RateLimitError("tokens per minute rate limit; Limit 8000, Requested 8657")
    ) is None
    assert provider.max_completion_tokens == 4096
