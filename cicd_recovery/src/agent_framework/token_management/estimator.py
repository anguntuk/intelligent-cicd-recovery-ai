"""Token estimation with provider tokenizer support and a conservative fallback."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from typing import Any

from agent_framework.core.models import AgentMessage, ToolDefinition


class TokenEstimator:
    """Estimate serialized request tokens without binding to one model vendor.

    If an adapter exposes ``count_tokens(text)``, that tokenizer is used.
    Otherwise, a configurable character heuristic is returned explicitly as an
    estimate, never presented as provider-reported usage.
    """

    def __init__(self, chars_per_token: float = 4.0) -> None:
        if chars_per_token <= 0:
            raise ValueError("chars_per_token must be positive")
        self.chars_per_token = chars_per_token

    @staticmethod
    def serialize_request(
        messages: Sequence[AgentMessage],
        tools: Sequence[ToolDefinition] | None = None,
    ) -> tuple[str, str]:
        message_payload = []
        for message in messages:
            payload: dict[str, Any] = {
                "role": message.role.value,
                "content": message.content,
            }
            if message.name:
                payload["name"] = message.name
            if message.tool_call_id:
                payload["tool_call_id"] = message.tool_call_id
            if message.tool_calls:
                payload["tool_calls"] = [
                    {"name": call.name, "arguments": call.arguments}
                    for call in message.tool_calls
                ]
            message_payload.append(payload)
        tool_payload = [
            {
                "name": item.name,
                "description": item.description,
                "parameters": item.parameters,
            }
            for item in (tools or [])
        ]
        return (
            json.dumps(message_payload, ensure_ascii=False, default=str),
            json.dumps(tool_payload, ensure_ascii=False, default=str),
        )

    def estimate(
        self,
        messages: Sequence[AgentMessage],
        tools: Sequence[ToolDefinition] | None = None,
        provider: Any | None = None,
    ) -> tuple[int, int, str]:
        message_text, tool_text = self.serialize_request(messages, tools)
        count_tokens = getattr(provider, "count_tokens", None) if provider else None
        if callable(count_tokens):
            try:
                message_tokens = int(count_tokens(message_text))
                tool_tokens = int(count_tokens(tool_text)) if tool_text else 0
                if message_tokens >= 0 and tool_tokens >= 0:
                    return message_tokens, tool_tokens, "provider_tokenizer"
            except Exception:
                # Token estimation must never prevent an otherwise valid call.
                pass
        message_tokens = math.ceil(len(message_text) / self.chars_per_token)
        tool_tokens = math.ceil(len(tool_text) / self.chars_per_token) if tool_text else 0
        return message_tokens, tool_tokens, f"character_heuristic_{self.chars_per_token:g}_chars_per_token"
