
from collections.abc import Mapping, Sequence
import re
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
    """Groq implementation with adaptive per-response token budgeting."""

    MIN_ADAPTIVE_COMPLETION_TOKENS = 256

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 2,
        client: Any | None = None,
        max_completion_tokens: int | None = None,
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

        self.model = model
        self.max_completion_tokens = configured_completion_tokens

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

    @staticmethod
    def _parse_tpm_limit_error(error: Exception) -> tuple[int, int] | None:
        """Return (limit, requested) only for explicit Groq TPM errors."""
        message = str(error)
        folded = message.casefold()
        status_code = getattr(error, "status_code", None)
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

    def adapt_completion_budget_for_error(self, error: Exception) -> dict[str, int] | None:
        """Reduce only this response's token allowance after an explicit TPM rejection.

        This is not an investigation/tool-call limit. Longer answers continue in
        subsequent responses, and context compaction remains available when the
        prompt itself is still too large.
        """
        parsed = self._parse_tpm_limit_error(error)
        if parsed is None:
            return None

        limit, requested = parsed
        current = self.max_completion_tokens
        if requested <= limit or current <= self.MIN_ADAPTIVE_COMPLETION_TOKENS:
            return None

        overage = requested - limit
        headroom = max(128, current // 20)
        revised = max(
            self.MIN_ADAPTIVE_COMPLETION_TOKENS,
            current - overage - headroom,
        )
        if revised >= current:
            return None

        self.max_completion_tokens = revised
        return {
            "limit": limit,
            "requested": requested,
            "previous_completion_tokens": current,
            "new_completion_tokens": revised,
        }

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
