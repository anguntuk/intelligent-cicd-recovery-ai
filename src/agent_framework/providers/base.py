from abc import ABC, abstractmethod
from typing import Sequence
from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    ToolDefinition,
)


class LLMProvider(ABC):
    """
    Common interface for all LLM providers.
    """

    @abstractmethod
    def generate_response(
        self,
        messages: Sequence[AgentMessage],
        tools: Sequence[ToolDefinition] | None = None,
    ) -> AgentResponse:
        """
        Send messages and available tool definitions
        to the LLM and return a normalized response.
        """
        raise NotImplementedError