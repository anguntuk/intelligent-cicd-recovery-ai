from agent_framework.core.models import (
    AgentMessage, AgentResponse, FinishReason, MessageRole, TokenUsage
)
from agent_framework.core.orchestrator import AgentOrchestrator
from agent_framework.core.state import AgentState, AgentStatus
from agent_framework.safety.policy import SafetyPolicy
from agent_framework.tools.executor import ToolExecutor
from agent_framework.tools.registry import ToolRegistry


class EmptyThenFinalProvider:
    def __init__(self):
        self.calls = []
        self.max_completion_tokens = 4096
        self.restored = 0

    def restore_completion_budget(self):
        self.restored += 1
        self.max_completion_tokens = 4096
        return self.max_completion_tokens

    def generate_response(self, messages, tools=None):
        self.calls.append((messages, tools))
        if len(self.calls) == 1:
            return AgentResponse(
                message=AgentMessage(role=MessageRole.ASSISTANT, content=None),
                finish_reason=FinishReason.LENGTH,
                usage=TokenUsage(input_tokens=100, output_tokens=256, total_tokens=356),
                raw_finish_reason="length",
                reasoning_characters=1800,
            )
        return AgentResponse(
            message=AgentMessage(
                role=MessageRole.ASSISTANT,
                content="Root cause: build.js reads a required runtime config that is not generated.",
            ),
            finish_reason=FinishReason.STOP,
            raw_finish_reason="stop",
        )


def test_empty_length_response_retries_with_restored_completion_budget():
    provider = EmptyThenFinalProvider()
    executor = ToolExecutor(registry=ToolRegistry(), policy=SafetyPolicy())
    state = AgentState(messages=[
        AgentMessage(role=MessageRole.SYSTEM, content="Read-only investigator."),
        AgentMessage(role=MessageRole.USER, content="Investigate the unknown CI failure."),
    ])

    result = AgentOrchestrator(provider=provider, executor=executor).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert "Root cause" in result.final_answer
    assert result.empty_response_events == 1
    assert result.empty_response_retries == 1
    assert result.last_finish_reason == "stop"
    assert result.last_response_reasoning_characters == 0
    assert provider.restored == 1
    assert len(provider.calls) == 2
    assert provider.calls[1][1] == []


def test_no_progress_finalization_recovers_from_empty_provider_message():
    from agent_framework.core.models import ToolCall
    from agent_framework.safety.policy import ToolAccessLevel
    from agent_framework.tools.base import BaseTool
    from agent_framework.tools.registry import ToolRegistry

    class StableReadTool(BaseTool):
        def __init__(self):
            super().__init__(
                name="stable_read",
                description="Return stable read-only evidence",
                parameters_schema={
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
                access_level=ToolAccessLevel.READ_ONLY,
                cacheable=True,
            )
            self.calls = 0

        def execute(self, arguments):
            self.calls += 1
            return {"finding": "The build reads runtime-config.json."}

    class NoProgressThenFinalProvider(EmptyThenFinalProvider):
        def generate_response(self, messages, tools=None):
            self.calls.append((messages, tools))
            call_number = len(self.calls)
            if call_number <= 3:
                return AgentResponse(
                    message=AgentMessage(
                        role=MessageRole.ASSISTANT,
                        tool_calls=[ToolCall(f"call-{call_number}", "stable_read", {})],
                    ),
                    finish_reason=FinishReason.TOOL_CALLS,
                )
            if call_number == 4:
                return AgentResponse(
                    message=AgentMessage(role=MessageRole.ASSISTANT, content=None),
                    finish_reason=FinishReason.LENGTH,
                    raw_finish_reason="length",
                    reasoning_characters=1200,
                )
            return AgentResponse(
                message=AgentMessage(
                    role=MessageRole.ASSISTANT,
                    content="The current evidence shows the build expects a runtime configuration file.",
                ),
                finish_reason=FinishReason.STOP,
                raw_finish_reason="stop",
            )

    tool = StableReadTool()
    registry = ToolRegistry()
    registry.register(tool)
    provider = NoProgressThenFinalProvider()
    state = AgentState(messages=[
        AgentMessage(role=MessageRole.SYSTEM, content="Read-only investigator."),
        AgentMessage(role=MessageRole.USER, content="Investigate the unknown CI failure."),
    ])

    result = AgentOrchestrator(
        provider=provider,
        executor=ToolExecutor(registry=registry, policy=SafetyPolicy()),
    ).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert result.no_progress_events == 1
    assert result.empty_response_events == 1
    assert result.empty_response_retries == 1
    assert tool.calls == 1
    assert len(provider.calls) == 5
    assert provider.calls[3][1] == []
    assert provider.calls[4][1] == []
    assert "runtime configuration" in result.final_answer
