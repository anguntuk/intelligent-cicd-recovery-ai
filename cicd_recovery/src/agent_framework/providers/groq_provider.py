"""Groq Chat Completions adapter shared by Groq-supported models."""

from collections.abc import Mapping, Sequence
from typing import Any

from agent_framework.core.models import AgentMessage, AgentResponse, ToolDefinition
from agent_framework.providers.base import LLMProvider, ProviderCapabilities
from agent_framework.providers.errors import normalize_provider_exception
from agent_framework.providers.groq_mapping import (
    message_to_groq,
    response_from_groq,
    tools_to_groq,
)


class GroqProvider(LLMProvider):
    """Thin, model-agnostic adapter for Groq Chat Completions.

    The model is selected through configuration. This adapter deliberately does
    not set max_completion_tokens, context-window targets, reasoning settings,
    or temperature defaults. Native model/provider capabilities remain in force.
    """

    provider_name = "groq"

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        timeout: float = 30.0,
        client: Any | None = None,
    ) -> None:
        if not isinstance(model, str) or not model.strip():
            raise ValueError("A valid Groq model is required")
        if timeout <= 0:
            raise ValueError("Timeout must be positive")

        self.model = model.strip()

        if client is None:
            try:
                from groq import Groq
            except ImportError as exc:
                raise RuntimeError(
                    "Groq SDK is not installed. Install the groq package."
                ) from exc

            # Retries are handled once by ResilientLLMProvider. Disable hidden
            # SDK retries so rate-limit/quota behavior remains transparent.
            self.client = Groq(
                api_key=api_key,
                timeout=timeout,
                max_retries=0,
            )
        else:
            self.client = client

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            supports_tools=True,
            supports_json_mode=True,
            supports_streaming=False,
            context_window_tokens=None,
            exact_token_estimation=False,
        )

    def generate_response(
        self,
        messages: Sequence[AgentMessage],
        tools: Sequence[ToolDefinition] | None = None,
    ) -> AgentResponse:
        request: dict[str, Any] = {
            "model": self.model,
            "messages": [message_to_groq(message) for message in messages],
        }

        if tools:
            request["tools"] = tools_to_groq(list(tools))
            request["tool_choice"] = "auto"
        # When no tools are supplied, omit both tools and tool_choice. This is
        # the most portable text-only request across Groq-supported models.

        try:
            completion = self.client.chat.completions.create(**request)
        except Exception as exc:
            raise normalize_provider_exception(exc, provider=self.provider_name) from exc

        if isinstance(completion, Mapping):
            payload = completion
        elif hasattr(completion, "to_dict"):
            payload = completion.to_dict()
        else:
            raise TypeError("Unsupported Groq response format")

        if not isinstance(payload, Mapping):
            raise TypeError("Groq SDK returned an invalid response")

        return response_from_groq(payload)
