from collections import deque
from typing import Sequence

from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    ToolDefinition,
)

from agent_framework.providers.base import LLMProvider


class MockLLMProvider(LLMProvider):
    """
    Simulates an LLM provider without making API calls.
    """

    def __init__(self, responses: list[AgentResponse]):
        self._responses = deque(responses)

        self.last_messages = []
        self.last_tools = None

    def generate_response(
        self,
        messages: Sequence[AgentMessage],
        tools: Sequence[ToolDefinition] | None = None,
    ) -> AgentResponse:

        if not self._responses:
            raise RuntimeError("No mock responses available")

        self.last_messages = list(messages)
        self.last_tools = list(tools) if tools is not None else None

        return self._responses.popleft()