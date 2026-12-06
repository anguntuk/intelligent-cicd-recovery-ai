from abc import ABC, abstractmethod
from typing import Any

from agent_framework.core.models import ToolDefinition
from agent_framework.safety.policy import ToolAccessLevel


class BaseTool(ABC):
    def __init__(
        self,
        name: str,
        description: str,
        parameters_schema: dict[str, Any],
        access_level: ToolAccessLevel = ToolAccessLevel.UNKNOWN,
        cacheable: bool = False,
    ):
        self.name = name
        self.description = description
        self.parameters_schema = parameters_schema
        self.access_level = access_level
        # Caching is opt-in. Read-only does not automatically mean deterministic.
        self.cacheable = bool(cacheable)

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description=self.description,
            parameters=self.parameters_schema,
        )

    @abstractmethod
    def execute(self, arguments: dict[str, Any]) -> Any:
        raise NotImplementedError
