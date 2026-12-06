
import json
from typing import Any

from agent_framework.core.models import (
    AgentMessage,
    MessageRole,
)

from agent_framework.core.models import ToolDefinition

from collections.abc import Mapping

from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    FinishReason,
    MessageRole,
    ToolCall,
    TokenUsage,
)

def message_to_groq(
    message: AgentMessage,
) -> dict[str, Any]:

    # Convert our Enum into a normal string
    payload = {
        "role": message.role.value
    }

    # Add message text when available
    if message.content is not None:
        payload["content"] = message.content

    # Convert assistant tool calls
    if message.role == MessageRole.ASSISTANT:

        if message.tool_calls:

            payload["tool_calls"] = [
                {
                    "id": tool_call.id,
                    "type": "function",
                    "function": {
                        "name": tool_call.name,
                        "arguments": json.dumps(
                            tool_call.arguments
                        ),
                    },
                }
                for tool_call in message.tool_calls
            ]

    # Convert Python tool results
    if message.role == MessageRole.TOOL:

        if not message.tool_call_id:
            raise ValueError(
                "Tool result must contain tool_call_id"
            )

        if not message.name:
            raise ValueError(
                "Tool result must contain tool name"
            )

        payload["tool_call_id"] = message.tool_call_id
        payload["name"] = message.name

        if message.content is None:
            payload["content"] = ""

    return payload


def tool_to_groq(
    tool: ToolDefinition,
) -> dict[str, Any]:

    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }


def tools_to_groq(
    tools: list[ToolDefinition],
) -> list[dict[str, Any]]:

    return [
        tool_to_groq(tool)
        for tool in tools
    ]

def normalize_finish_reason(
    reason: str | None,
) -> FinishReason:

    mapping = {
        "stop": FinishReason.STOP,
        "tool_calls": FinishReason.TOOL_CALLS,
        "length": FinishReason.LENGTH,
        "content_filter": FinishReason.CONTENT_FILTER,
    }

    return mapping.get(reason, FinishReason.UNKNOWN)


def response_from_groq(
    payload: Mapping[str, Any],
) -> AgentResponse:
    """
    Convert a Groq Chat Completion response dictionary
    into our framework's standard AgentResponse.
    """

    if not isinstance(payload, Mapping):
        raise TypeError("Groq response must be a mapping")

    # 1. Extract response choices
    choices = payload.get("choices")

    if not isinstance(choices, list) or not choices:
        raise ValueError("Groq response contains no choices")

    choice = choices[0]

    if not isinstance(choice, Mapping):
        raise ValueError("Invalid Groq response choice")

    # 2. Extract assistant message
    raw_message = choice.get("message")

    if not isinstance(raw_message, Mapping):
        raise ValueError("Groq response message is missing")

    if raw_message.get("role") != "assistant":
        raise ValueError("Expected an assistant message")

    content = raw_message.get("content")

    if content is not None and not isinstance(content, str):
        raise ValueError("Assistant content must be a string or None")

    reasoning = raw_message.get("reasoning")
    if reasoning is not None and not isinstance(reasoning, str):
        raise ValueError("Assistant reasoning must be a string or None")
    reasoning_characters = len(reasoning or "")

    # 3. Extract and normalize tool calls
    raw_tool_calls = raw_message.get("tool_calls") or []

    if not isinstance(raw_tool_calls, list):
        raise ValueError("Groq tool_calls must be a list")

    tool_calls = []

    for raw_call in raw_tool_calls:

        if not isinstance(raw_call, Mapping):
            raise ValueError("Invalid Groq tool call")

        call_id = raw_call.get("id")
        function = raw_call.get("function")

        if not isinstance(call_id, str) or not call_id:
            raise ValueError("Tool call ID is missing")

        if not isinstance(function, Mapping):
            raise ValueError("Tool function is missing")

        function_name = function.get("name")
        raw_arguments = function.get("arguments")

        if not isinstance(function_name, str) or not function_name:
            raise ValueError("Tool function name is missing")

        if not isinstance(raw_arguments, str):
            raise ValueError("Tool arguments must be JSON text")

        # Convert JSON text into a Python dictionary
        arguments = json.loads(raw_arguments)

        if not isinstance(arguments, dict):
            raise ValueError("Tool arguments must decode to a JSON object")

        tool_calls.append(
            ToolCall(
                id=call_id,
                name=function_name,
                arguments=arguments,
            )
        )

    # 4. Create our standardized assistant message
    assistant_message = AgentMessage(
        role=MessageRole.ASSISTANT,
        content=content,
        tool_calls=tool_calls,
    )

    # 5. Normalize finish reason
    raw_finish_reason = choice.get("finish_reason")
    finish_reason = normalize_finish_reason(raw_finish_reason)

    # 6. Normalize token usage
    raw_usage = payload.get("usage") or {}

    if not isinstance(raw_usage, Mapping):
        raise ValueError("Invalid Groq usage information")

    usage = TokenUsage(
        input_tokens=raw_usage.get("prompt_tokens"),
        output_tokens=raw_usage.get("completion_tokens"),
        total_tokens=raw_usage.get("total_tokens"),
    )

    # 7. Return standardized response
    return AgentResponse(
        message=assistant_message,
        finish_reason=finish_reason,
        usage=usage,
        reasoning_characters=reasoning_characters,
        raw_finish_reason=(
            raw_finish_reason if isinstance(raw_finish_reason, str) else None
        ),
    )
