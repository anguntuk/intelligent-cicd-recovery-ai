from agent_framework.safety.policy import SafetyPolicy, ToolAccessLevel
from agent_framework.tools.base import BaseTool
from agent_framework.tools.executor import ToolExecutor
from agent_framework.tools.registry import ToolRegistry


class ProbeTool(BaseTool):
    def __init__(self, *, cacheable: bool, access_level: ToolAccessLevel):
        super().__init__(
            name=f"probe_{cacheable}_{access_level.value}",
            description="Cache policy test tool",
            parameters_schema={"type": "object", "properties": {}, "additionalProperties": False},
            access_level=access_level,
            cacheable=cacheable,
        )

    def execute(self, arguments):
        return {"ok": True}


def test_cacheability_requires_explicit_opt_in_and_read_only_access():
    registry = ToolRegistry()
    readonly_cacheable = ProbeTool(cacheable=True, access_level=ToolAccessLevel.READ_ONLY)
    readonly_uncacheable = ProbeTool(cacheable=False, access_level=ToolAccessLevel.READ_ONLY)
    write_cacheable = ProbeTool(cacheable=True, access_level=ToolAccessLevel.WRITE)
    registry.register(readonly_cacheable)
    registry.register(readonly_uncacheable)
    registry.register(write_cacheable)

    executor = ToolExecutor(registry=registry, policy=SafetyPolicy())

    assert executor.is_cacheable(readonly_cacheable.name) is True
    assert executor.is_cacheable(readonly_uncacheable.name) is False
    assert executor.is_cacheable(write_cacheable.name) is False
    assert executor.is_cacheable("unregistered_tool") is False
