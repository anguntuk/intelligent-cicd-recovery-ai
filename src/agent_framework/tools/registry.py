
from agent_framework.tools.base import BaseTool
from agent_framework.core.models import ToolDefinition


class ToolRegistry:

    def __init__(self):
        self._tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:

        if tool.name in self._tools:
            raise ValueError(
                f"Tool '{tool.name}' is already registered"
            )

        self._tools[tool.name] = tool

    def get_tool(self, name: str) -> BaseTool:

        tool = self._tools.get(name)

        if tool is None:
            raise KeyError(
                f"Tool '{name}' is not registered"
            )

        return tool

    def get_definitions(self) -> list[ToolDefinition]:

        return [
            tool.definition()
            for tool in self._tools.values()
        ]
