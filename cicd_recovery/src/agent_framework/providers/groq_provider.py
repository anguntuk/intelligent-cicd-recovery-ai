
from collections.abc import Mapping, Sequence
import re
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
    """Groq provider with explicit reasoning and completion settings."""

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 0,
        client: Any | None = None,
        max_completion_tokens: int | None = None,
        context_window_tokens: int | None = None,
    ):

        if not isinstance(model, str) or not model.strip():
            raise ValueError("A valid Groq model is required")

        if timeout <= 0:
            raise ValueError("Timeout must be positive")

        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")

        configured_completion_tokens = max_completion_tokens
        if configured_completion_tokens is None:
            import os

            raw_value = os.environ.get("GROQ_MAX_COMPLETION_TOKENS", "4096")
            try:
                configured_completion_tokens = int(raw_value)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "GROQ_MAX_COMPLETION_TOKENS must be a positive integer"
                ) from exc
        if type(configured_completion_tokens) is not int or configured_completion_tokens < 1:
            raise ValueError("max_completion_tokens must be a positive integer")

        if context_window_tokens is None:
            import os
            raw_context_window = os.environ.get("AGENT_MODEL_CONTEXT_TOKENS", "").strip()
            if raw_context_window:
                try:
                    context_window_tokens = int(raw_context_window)
                except ValueError as exc:
                    raise ValueError(
                        "AGENT_MODEL_CONTEXT_TOKENS must be a positive integer"
                    ) from exc
        if context_window_tokens is not None and (
            type(context_window_tokens) is not int or context_window_tokens < 1
        ):
            raise ValueError("context_window_tokens must be a positive integer")

        self.provider_name = "groq"
        self.model = model
        self.context_window_tokens = context_window_tokens
        self.initial_max_completion_tokens = configured_completion_tokens
        self.max_completion_tokens = configured_completion_tokens
        self.reasoning_effort = "medium"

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
            context_window_tokens=self.context_window_tokens,
            exact_token_estimation=False,
        )

    @staticmethod
    def parse_tpm_limit_error(error: Exception) -> tuple[int, int] | None:
        """Return (limit, requested) for the explicit Groq token-budget error."""
        message = str(error)
        folded = message.casefold()
        status_code = getattr(error, "status_code", None)
        # A real HTTP 429 is a time-window rate limit, not a prompt-size error.
        if status_code == 429 or "429 too many requests" in folded:
            return None
        if "tokens per minute" not in folded and "tpm" not in folded:
            return None
        match = re.search(
            r"Limit\s+([\d,]+)\s*,\s*Requested\s+([\d,]+)",
            message,
            flags=re.IGNORECASE,
        )
        if not match:
            return None
        try:
            return int(match.group(1).replace(",", "")), int(
                match.group(2).replace(",", "")
            )
        except ValueError:
            return None

    def restore_completion_budget(self) -> int:
        """Restore the configured per-response completion allowance."""
        self.max_completion_tokens = self.initial_max_completion_tokens
        return self.max_completion_tokens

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
            # Groq may reserve the model's default completion allowance when
            # this is omitted. Make the per-response allowance explicit; the
            # orchestrator can continue a longer final answer across responses.
            "max_completion_tokens": self.max_completion_tokens,
        }

        # GPT-OSS supports explicit reasoning controls. Hidden format returns
        # the final answer without placing internal reasoning in message text.
        if self.model.startswith("openai/gpt-oss-"):
            request["reasoning_format"] = "hidden"
            request["reasoning_effort"] = self.reasoning_effort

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
