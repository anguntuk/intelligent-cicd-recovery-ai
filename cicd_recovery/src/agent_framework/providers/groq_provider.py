
from collections.abc import Mapping, Sequence
from typing import Any

from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    ToolDefinition,
)

from agent_framework.providers.base import LLMProvider, ProviderCapabilities
from agent_framework.providers.errors import normalize_provider_exception

from agent_framework.providers.groq_mapping import (
    message_to_groq,
    tools_to_groq,
    response_from_groq,
)


class GroqProvider(LLMProvider):
    """Groq adapter without an application-imposed output-token ceiling."""

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 0,
        client: Any | None = None,
    ):
        if not isinstance(model, str) or not model.strip():
            raise ValueError("A valid Groq model is required")
        if timeout <= 0:
            raise ValueError("Timeout must be positive")
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")

        self.provider_name = "groq"
        self.model = model

        # Allow a fake client during testing. Otherwise initialize the SDK.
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
                # Retry policy is owned by the provider-neutral resilience wrapper.
                max_retries=max_retries,
            )
        else:
            self.client = client

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            supports_tools=True,
            supports_json_mode=True,
            supports_streaming=False,
            exact_token_estimation=False,
        )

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
            # Do not impose an application-level completion-token ceiling.
            # The provider/model applies its native output and context limits.
        }

        # GPT-OSS supports explicit reasoning controls. Hidden format returns
        # the final answer without placing internal reasoning in message text.
        if self.model.startswith("openai/gpt-oss-"):
            request["reasoning_format"] = "hidden"

        # 3. Make tool availability explicit. In finalization, an empty list
        # means tools are disabled; do not rely only on model-side defaults.
        if tools:
            request["tools"] = tools_to_groq(list(tools))
            request["tool_choice"] = "auto"
        else:
            request["tool_choice"] = "none"
            # Final-answer requests are text-only. A deterministic temperature
            # reduces stochastic tool-call attempts during this phase.
            request["temperature"] = 0

        # 4. Call the Groq API
        try:
            completion = self.client.chat.completions.create(**request)
        except Exception as exc:
            raise normalize_provider_exception(exc, provider=self.provider_name) from exc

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
