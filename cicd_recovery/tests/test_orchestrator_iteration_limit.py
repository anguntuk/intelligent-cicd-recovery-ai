import json

from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    FinishReason,
    MessageRole,
    ToolCall,
)
from agent_framework.core.orchestrator import AgentOrchestrator
from agent_framework.core.state import AgentState, AgentStatus
from agent_framework.providers.mock import MockLLMProvider
from agent_framework.safety.policy import SafetyPolicy, ToolAccessLevel
from agent_framework.tools.base import BaseTool
from agent_framework.tools.executor import ToolExecutor
from agent_framework.tools.registry import ToolRegistry


class EchoTool(BaseTool):
    def __init__(self, *, cacheable: bool = False):
        super().__init__(
            name="echo",
            description="Returns the supplied message",
            parameters_schema={
                "type": "object",
                "properties": {"message": {"type": "string"}},
                "required": ["message"],
                "additionalProperties": False,
            },
            access_level=ToolAccessLevel.READ_ONLY,
            cacheable=cacheable,
        )
        self.calls = 0

    def execute(self, arguments):
        self.calls += 1
        return {"result": arguments["message"]}


def _tool_response(call_id: str, message: str) -> AgentResponse:
    return AgentResponse(
        message=AgentMessage(
            role=MessageRole.ASSISTANT,
            tool_calls=[
                ToolCall(id=call_id, name="echo", arguments={"message": message})
            ],
        ),
        finish_reason=FinishReason.TOOL_CALLS,
    )


def _executor(tool: EchoTool) -> ToolExecutor:
    registry = ToolRegistry()
    registry.register(tool)
    return ToolExecutor(registry=registry, policy=SafetyPolicy())


def test_more_than_previous_iteration_and_tool_call_limits_are_allowed():
    tool = EchoTool(cacheable=False)
    responses = [
        _tool_response(f"call_{index}", f"investigation step {index}")
        for index in range(1, 24)
    ]
    responses.append(
        AgentResponse(
            message=AgentMessage(
                role=MessageRole.ASSISTANT,
                content="Investigation completed after collecting all 23 results.",
            ),
            finish_reason=FinishReason.STOP,
        )
    )
    provider = MockLLMProvider(responses=responses)
    state = AgentState(
        messages=[AgentMessage(role=MessageRole.USER, content="Investigate the failure.")]
    )

    result = AgentOrchestrator(provider=provider, executor=_executor(tool)).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert result.iteration == 24
    assert result.tool_calls_requested == 23
    assert result.tool_executions == 23
    assert tool.calls == 23
    assert result.tool_cache_hits == 0
    assert "23 results" in result.final_answer


def test_successful_read_only_duplicate_reuses_result_with_new_tool_call_id():
    tool = EchoTool(cacheable=True)
    provider = MockLLMProvider(
        responses=[
            _tool_response("call_original", "same evidence"),
            _tool_response("call_duplicate", "same evidence"),
            AgentResponse(
                message=AgentMessage(
                    role=MessageRole.ASSISTANT,
                    content="The cached result confirms the same evidence.",
                ),
                finish_reason=FinishReason.STOP,
            ),
        ]
    )
    state = AgentState(
        messages=[AgentMessage(role=MessageRole.USER, content="Investigate the failure.")]
    )

    result = AgentOrchestrator(provider=provider, executor=_executor(tool)).run(state)
    tool_messages = [message for message in result.messages if message.role == MessageRole.TOOL]
    cached_payload = json.loads(tool_messages[1].content)

    assert result.status == AgentStatus.COMPLETED
    assert tool.calls == 1
    assert result.tool_executions == 1
    assert result.tool_cache_hits == 1
    assert cached_payload["tool_call_id"] == "call_duplicate"
    assert cached_payload["cache_reused"] is True
    assert cached_payload["cached_from_tool_call_id"] == "call_original"
    assert cached_payload["output"] == {"result": "same evidence"}


def test_repeated_identical_cached_request_triggers_final_answer_without_more_tools():
    tool = EchoTool(cacheable=True)
    provider = MockLLMProvider(
        responses=[
            _tool_response("call_1", "same evidence"),
            _tool_response("call_2", "same evidence"),
            _tool_response("call_3", "same evidence"),
            AgentResponse(
                message=AgentMessage(
                    role=MessageRole.ASSISTANT,
                    content="The repeated search added no evidence; this is the diagnosis.",
                ),
                finish_reason=FinishReason.STOP,
            ),
        ]
    )
    state = AgentState(
        messages=[AgentMessage(role=MessageRole.USER, content="Investigate the failure.")]
    )

    result = AgentOrchestrator(provider=provider, executor=_executor(tool)).run(state)
    tool_messages = [message for message in result.messages if message.role == MessageRole.TOOL]
    no_progress_payload = json.loads(tool_messages[-1].content)

    assert result.status == AgentStatus.COMPLETED
    assert result.iteration == 4
    assert tool.calls == 1
    assert result.tool_cache_hits == 1
    assert result.no_progress_events == 1
    assert result.tool_no_progress_guard_events == 1
    assert result.tool_rejections == 0
    assert result.finalization_reason is not None
    assert no_progress_payload["status"] == "no_progress"
    assert no_progress_payload["error"]["type"] == "NoProgressDetected"
    assert no_progress_payload["error"]["category"] == "orchestration_guard"
    assert provider.last_tools == []
    assert "diagnosis" in result.final_answer


def test_failed_tool_results_are_not_cached_and_identical_failure_is_detected():
    class FailingTool(EchoTool):
        def __init__(self):
            super().__init__(cacheable=True)

        def execute(self, arguments):
            self.calls += 1
            raise ValueError("same controlled failure")

    tool = FailingTool()
    provider = MockLLMProvider(
        responses=[
            _tool_response("call_1", "failing request"),
            _tool_response("call_2", "failing request"),
            AgentResponse(
                message=AgentMessage(
                    role=MessageRole.ASSISTANT,
                    content="The diagnostic tool repeatedly failed with the same error.",
                ),
                finish_reason=FinishReason.STOP,
            ),
        ]
    )
    state = AgentState(
        messages=[AgentMessage(role=MessageRole.USER, content="Investigate the failure.")]
    )

    result = AgentOrchestrator(provider=provider, executor=_executor(tool)).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert tool.calls == 2  # Failed results are not served from the success cache.
    assert result.tool_cache_hits == 0
    assert result.tool_failures == 2
    assert result.no_progress_events == 1
    assert result.finalization_reason is not None
