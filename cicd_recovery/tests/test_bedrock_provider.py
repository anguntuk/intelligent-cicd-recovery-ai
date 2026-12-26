from __future__ import annotations

import pytest

from agent_framework.core.models import (
    AgentMessage,
    FinishReason,
    MessageRole,
    ToolCall,
    ToolDefinition,
)
from agent_framework.providers.bedrock_provider import BedrockProvider
from agent_framework.providers.errors import ProviderError, ProviderErrorCategory


class FakeBedrockClient:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.last_request = None
        self.calls = 0

    def converse(self, **kwargs):
        self.calls += 1
        self.last_request = kwargs
        if self.error is not None:
            raise self.error
        return self.response


class FakeAWSClientError(Exception):
    def __init__(self, code, message, status, headers=None):
        super().__init__(message)
        self.response = {
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {
                "HTTPStatusCode": status,
                "HTTPHeaders": headers or {},
            },
        }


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


def test_bedrock_text_response_uses_converse_and_preserves_model_defaults():
    client = FakeBedrockClient(response={
        "output": {"message": {"role": "assistant", "content": [{"text": "Investigation result."}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 321, "outputTokens": 87, "totalTokens": 408},
    })
    provider = BedrockProvider(
        model="amazon.nova-lite-v1:0",
        region_name="us-east-1",
        client=client,
    )

    response = provider.generate_response([
        AgentMessage(role=MessageRole.SYSTEM, content="You are read-only."),
        AgentMessage(role=MessageRole.USER, content="Investigate the failure."),
    ])

    request = client.last_request
    assert request["modelId"] == "amazon.nova-lite-v1:0"
    assert request["system"] == [{"text": "You are read-only."}]
    assert request["messages"] == [{
        "role": "user",
        "content": [{"text": "Investigate the failure."}],
    }]
    assert "inferenceConfig" not in request
    assert response.message.content == "Investigation result."
    assert response.finish_reason == FinishReason.STOP
    assert response.usage.input_tokens == 321
    assert response.usage.output_tokens == 87
    assert response.usage.total_tokens == 408


def test_bedrock_tool_call_and_parallel_tool_results_are_normalized():
    client = FakeBedrockClient(response={
        "output": {"message": {
            "role": "assistant",
            "content": [{
                "toolUse": {
                    "toolUseId": "tool-use-1",
                    "name": "inspect_file",
                    "input": {"file_path": "frontend/src/index.html"},
                }
            }],
        }},
        "stopReason": "tool_use",
        "usage": {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120},
    })
    provider = BedrockProvider(model="amazon.nova-lite-v1:0", client=client)
    messages = [
        AgentMessage(role=MessageRole.USER, content="Inspect the page."),
        AgentMessage(
            role=MessageRole.ASSISTANT,
            tool_calls=[ToolCall(
                id="prior-tool-1",
                name="inspect_file",
                arguments={"file_path": "frontend/src/index.html"},
            )],
        ),
        AgentMessage(
            role=MessageRole.TOOL,
            tool_call_id="prior-tool-1",
            name="inspect_file",
            content='{"status":"succeeded","output":{"title":"Dashboard"}}',
        ),
        AgentMessage(
            role=MessageRole.TOOL,
            tool_call_id="prior-tool-2",
            name="inspect_file",
            content='{"status":"failed","error":{"message":"Not found"}}',
        ),
    ]

    response = provider.generate_response(messages, tools=TOOLS)
    request = client.last_request

    assert request["toolConfig"]["tools"][0]["toolSpec"]["name"] == "inspect_file"
    assert request["messages"][1]["content"][0]["toolUse"]["toolUseId"] == "prior-tool-1"
    tool_results_message = request["messages"][2]
    assert tool_results_message["role"] == "user"
    assert len(tool_results_message["content"]) == 2
    assert tool_results_message["content"][1]["toolResult"]["status"] == "error"
    assert response.finish_reason == FinishReason.TOOL_CALLS
    assert response.message.tool_calls[0].name == "inspect_file"
    assert response.message.tool_calls[0].arguments == {"file_path": "frontend/src/index.html"}


def test_bedrock_requires_a_model_and_positive_timeout():
    with pytest.raises(ValueError, match="model"):
        BedrockProvider(model=" ", client=FakeBedrockClient())
    with pytest.raises(ValueError, match="Timeout"):
        BedrockProvider(model="amazon.nova-lite-v1:0", timeout=0, client=FakeBedrockClient())


@pytest.mark.parametrize(
    ("code", "status", "category", "retryable"),
    [
        ("ThrottlingException", 429, ProviderErrorCategory.RATE_LIMIT, True),
        ("ServiceQuotaExceededException", 400, ProviderErrorCategory.QUOTA_EXHAUSTED, False),
        ("AccessDeniedException", 403, ProviderErrorCategory.AUTHORIZATION, False),
        ("ModelNotReadyException", 503, ProviderErrorCategory.UNAVAILABLE, True),
        ("ModelTimeoutException", 504, ProviderErrorCategory.TIMEOUT, True),
        ("ValidationException", 400, ProviderErrorCategory.INVALID_REQUEST, False),
    ],
)
def test_bedrock_errors_normalize_to_provider_neutral_categories(code, status, category, retryable):
    client = FakeBedrockClient(error=FakeAWSClientError(code, "AWS Bedrock test error", status))
    provider = BedrockProvider(model="amazon.nova-lite-v1:0", client=client)

    with pytest.raises(ProviderError) as raised:
        provider.generate_response([
            AgentMessage(role=MessageRole.USER, content="Test")
        ])

    assert raised.value.category == category
    assert raised.value.retryable is retryable
    assert raised.value.provider == "bedrock"


def test_bedrock_throttling_respects_retry_after_header():
    client = FakeBedrockClient(error=FakeAWSClientError(
        "ThrottlingException",
        "Rate exceeded",
        429,
        {"retry-after": "2.5"},
    ))
    provider = BedrockProvider(model="amazon.nova-lite-v1:0", client=client)

    with pytest.raises(ProviderError) as raised:
        provider.generate_response([
            AgentMessage(role=MessageRole.USER, content="Test")
        ])

    assert raised.value.retry_after_seconds == 2.5
