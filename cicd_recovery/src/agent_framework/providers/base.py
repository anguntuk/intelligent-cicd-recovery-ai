from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Sequence

from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    ToolDefinition,
)


@dataclass(frozen=True)
class ProviderCapabilities:
    """Capabilities exposed by a provider adapter, not assumed by orchestration."""

    supports_tools: bool = True
    supports_json_mode: bool = False
    supports_streaming: bool = False
    context_window_tokens: int | None = None
    exact_token_estimation: bool = False


class LLMProvider(ABC):
    """Common provider contract used by the agent runtime."""

    provider_name = "unknown"
    model = "unknown"

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities()

    @abstractmethod
    def generate_response(
        self,
        messages: Sequence[AgentMessage],
        tools: Sequence[ToolDefinition] | None = None,
    ) -> AgentResponse:
        """Send normalized messages/tools and return a normalized response."""
        raise NotImplementedError
