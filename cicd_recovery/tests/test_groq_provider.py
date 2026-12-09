import pytest

from agent_framework.core.models import (
    AgentMessage,
    FinishReason,
    MessageRole,
    ToolDefinition,
)
from agent_framework.providers.groq_provider import GroqProvider


class FakeSDKResponse:
    def __init__(self, payload):
        self.payload = payload

    def to_dict(self):
        return self.payload


class FakeCompletions:
    def __init__(self, response):
        self.response = response
        self.last_request = None

    def create(self, **kwargs):
        self.last_request = kwargs
        return FakeSDKResponse(self.response)


class FakeGroqClient:
    def __init__(self, response):
        self.chat = type(
            "FakeChat",
            (),
            {"completions": FakeCompletions(response)},
        )()


FAKE_RESPONSE = {
    "choices": [{
        "message": {
            "role": "assistant",
            "content": "The frontend configuration is missing.",
            "tool_calls": None,
        },
        "finish_reason": "stop",
    }],
    "usage": {
        "prompt_tokens": 500,
        "completion_tokens": 100,
        "total_tokens": 600,
    },
}

MESSAGES = [
    AgentMessage(
        role=MessageRole.USER,
        content="Investigate frontend build failure.",
    )
]

TOOLS = [
    ToolDefinition(
        name="inspect_file",
        description="Read a repository file",
        parameters={
            "type": "object",
            "properties": {"file_path": {"type": "string"}},
            "required": ["file_path"],
            "additionalProperties": False,
        },
    )
]


@pytest.mark.parametrize(
    "model",
    [
        "openai/gpt-oss-20b",
        "openai/gpt-oss-120b",
        "llama-3.3-70b-versatile",
        "some-future-groq-model",
    ],
)
def test_groq_adapter_uses_configured_model_without_model_specific_request_fields(model):
    client = FakeGroqClient(FAKE_RESPONSE)
    provider = GroqProvider(model=model, client=client)

    response = provider.generate_response(MESSAGES, tools=TOOLS)
    request = client.chat.completions.last_request

    assert request["model"] == model
    assert response.message.content == "The frontend configuration is missing."
    assert response.finish_reason == FinishReason.STOP
    assert response.usage.input_tokens == 500
    assert response.usage.output_tokens == 100
    assert response.usage.total_tokens == 600
    assert request["tools"][0]["function"]["name"] == "inspect_file"
    assert request["tool_choice"] == "auto"

    # No application-defined token cap or model-family tuning is sent.
    assert "max_completion_tokens" not in request
    assert "max_tokens" not in request
    assert "reasoning_format" not in request
    assert "reasoning_effort" not in request
    assert "temperature" not in request


def test_text_only_request_omits_tool_fields_and_model_specific_settings():
    client = FakeGroqClient(FAKE_RESPONSE)
    provider = GroqProvider(model="openai/gpt-oss-120b", client=client)

    response = provider.generate_response(MESSAGES, tools=None)
    request = client.chat.completions.last_request

    assert response.message.content == "The frontend configuration is missing."
    assert "tools" not in request
    assert "tool_choice" not in request
    assert "max_completion_tokens" not in request
    assert "reasoning_format" not in request
    assert "temperature" not in request


def test_groq_provider_requires_model_and_positive_timeout():
    with pytest.raises(ValueError, match="model"):
        GroqProvider(model=" ", client=FakeGroqClient(FAKE_RESPONSE))
    with pytest.raises(ValueError, match="Timeout"):
        GroqProvider(model="openai/gpt-oss-20b", timeout=0, client=FakeGroqClient(FAKE_RESPONSE))
