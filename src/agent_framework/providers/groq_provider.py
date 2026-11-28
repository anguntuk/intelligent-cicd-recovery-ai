
from collections.abc import Mapping, Sequence
from typing import Any

from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    ToolDefinition,
)

from agent_framework.providers.base import LLMProvider

from agent_framework.providers.groq_mapping import (
    message_to_groq,
    tools_to_groq,
    response_from_groq,
)


class GroqProvider(LLMProvider):
    """
    Groq implementation of our generic LLMProvider interface.
    """

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 2,
        client: Any | None = None,
    ):

        if not isinstance(model, str) or not model.strip():
            raise ValueError("A valid Groq model is required")

        if timeout <= 0:
            raise ValueError("Timeout must be positive")

        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")

        self.model = model

        # Allow a fake client during testing.
        # Otherwise, initialize the official Groq SDK.
        if client is None:

            try:
                from groq import Groq

            except ImportError as exc:
                raise RuntimeError(
                    "Groq SDK is not installed. Run: pip install groq"
                ) from exc

            self.client = Groq(
                api_key=api_key,
                timeout=timeout,
                max_retries=max_retries,
            )

        else:
            self.client = client

    def generate_response(
        self,
        messages: Sequence[AgentMessage],
        tools: Sequence[ToolDefinition] | None = None,
    ) -> AgentResponse:

        # 1. Convert our messages to Groq format
        groq_messages = [
            message_to_groq(message)
            for message in messages
        ]

        # 2. Prepare the Groq API request
        request: dict[str, Any] = {
            "model": self.model,
            "messages": groq_messages,
        }

        # 3. Add available tools when supplied
        if tools:

            request["tools"] = tools_to_groq(list(tools))
            request["tool_choice"] = "auto"

        # 4. Call the Groq API
        completion = self.client.chat.completions.create(
            **request
        )

        # 5. Convert the SDK response into a dictionary
        if isinstance(completion, Mapping):
            payload = completion

        elif hasattr(completion, "to_dict"):
            payload = completion.to_dict()

        else:
            raise TypeError(
                "Unsupported Groq response format"
            )

        if not isinstance(payload, Mapping):
            raise TypeError(
                "Groq SDK returned an invalid response"
            )

        # 6. Convert into our standardized AgentResponse
        return response_from_groq(payload)
