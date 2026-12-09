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
from agent_framework.safety.policy import SafetyPolicy, ToolAccessLevel
from agent_framework.tools.base import BaseTool
from agent_framework.tools.executor import ToolExecutor
from agent_framework.tools.registry import ToolRegistry


class StableEvidenceTool(BaseTool):
    def __init__(self):
        super().__init__(
            name="stable_read",
            description="Read stable evidence",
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
        return {
            "file_path": "src/build.py",
            "contents": "The build reads settings.json before compilation.",
        }


def _executor(tool):
    registry = ToolRegistry()
    registry.register(tool)
    return ToolExecutor(registry=registry, policy=SafetyPolicy())


def _tool_call_response(call_id):
    return AgentResponse(
        message=AgentMessage(
            role=MessageRole.ASSISTANT,
            tool_calls=[ToolCall(call_id, "stable_read", {})],
        ),
        finish_reason=FinishReason.TOOL_CALLS,
        raw_finish_reason="tool_calls",
    )


class FinalizerProvider:
    def __init__(self, finalization_behaviors):
        self.calls = []
        self.finalization_behaviors = list(finalization_behaviors)

    def generate_response(self, messages, tools=None):
        self.calls.append((list(messages), list(tools or [])))
        if len(self.calls) <= 3:
            return _tool_call_response(f"call-{len(self.calls)}")

        behavior = self.finalization_behaviors.pop(0)
        if isinstance(behavior, Exception):
            raise behavior
        return behavior


def _final_response(text="Diagnosis based on the collected source evidence."):
    return AgentResponse(
        message=AgentMessage(role=MessageRole.ASSISTANT, content=text),
        finish_reason=FinishReason.STOP,
        raw_finish_reason="stop",
    )


def _initial_state():
    return AgentState(messages=[
        AgentMessage(
            role=MessageRole.SYSTEM,
            content=(
                "Investigation agent. Use list_evidence and get_evidence to retrieve "
                "additional information from the store."
            ),
        ),
        AgentMessage(
            role=MessageRole.USER,
            content="Investigate a build failure involving settings.json.",
        ),
    ])


def test_no_progress_switches_to_clean_text_only_finalizer_with_evidence():
    tool = StableEvidenceTool()
    provider = FinalizerProvider([_final_response()])
    state = _initial_state()

    result = AgentOrchestrator(provider, _executor(tool)).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert result.no_progress_events == 1
    assert result.context_compactions == 0
    assert tool.calls == 1
    assert provider.calls[3][1] == []
    final_messages = provider.calls[3][0]
    assert len(final_messages) == 2
    assert all(message.role in {MessageRole.SYSTEM, MessageRole.USER} for message in final_messages)
    assert "NO tools or functions available" in final_messages[0].content
    assert "get_evidence" not in final_messages[0].content
    assert "Use list_evidence" not in final_messages[1].content
    assert "settings.json" in final_messages[1].content
    assert "EV-000001" in final_messages[1].content
    assert "The build reads settings.json" in final_messages[1].content


def test_blocked_tool_call_during_finalization_gets_one_clean_retry():
    tool = StableEvidenceTool()
    provider = FinalizerProvider([
        RuntimeError(
            "400 BadRequestError: Tool choice is none, but model called a tool; "
            "code=tool_use_failed"
        ),
        _final_response("The source build reads settings.json before compilation."),
    ])
    state = _initial_state()

    result = AgentOrchestrator(provider, _executor(tool)).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert result.finalization_tool_call_errors == 1
    assert result.finalization_retry_count == 1
    assert result.context_compactions == 0
    assert result.finalization_fallback_used is False
    assert "settings.json" in result.final_answer
    assert provider.calls[3][1] == []
    assert provider.calls[4][1] == []
    assert "previous attempt tried to invoke a function" in provider.calls[4][0][1].content
    assert "get_evidence" not in provider.calls[4][0][0].content


def test_repeated_finalization_tool_error_returns_honest_evidence_fallback():
    tool = StableEvidenceTool()
    provider = FinalizerProvider([
        RuntimeError("Tool choice is none, but model called a tool"),
        RuntimeError("Tool call validation failed: model called a tool"),
    ])
    state = _initial_state()

    result = AgentOrchestrator(provider, _executor(tool)).run(state)

    assert result.status == AgentStatus.STOPPED
    assert result.finalization_tool_call_errors == 2
    assert result.finalization_retry_count == 1
    assert result.finalization_fallback_used is True
    assert "evidence inventory" in result.final_answer.lower()
    assert "EV-000001" in result.final_answer
    assert "settings.json" in result.final_answer
    assert "not a confirmed root-cause conclusion" in result.final_answer


def test_finalization_prompt_does_not_retain_investigator_tool_instructions():
    tool = StableEvidenceTool()
    provider = FinalizerProvider([_final_response()])
    state = _initial_state()

    AgentOrchestrator(provider, _executor(tool)).run(state)
    final_messages = provider.calls[3][0]

    assert final_messages[0].role == MessageRole.SYSTEM
    assert "read-only CI/CD investigation agent" not in final_messages[0].content
    assert "Use list_evidence" not in final_messages[0].content
    assert "get_evidence" not in final_messages[0].content
    assert all(not message.tool_calls for message in final_messages)
    assert all(message.role != MessageRole.TOOL for message in final_messages)


def test_finalization_evidence_payload_is_text_only_and_json_serializable():
    tool = StableEvidenceTool()
    provider = FinalizerProvider([_final_response()])
    state = _initial_state()

    AgentOrchestrator(provider, _executor(tool)).run(state)
    user_prompt = provider.calls[3][0][1].content
    payload = {
        "messages": [
            {"role": message.role.value, "content": message.content}
            for message in provider.calls[3][0]
        ],
        "tools": provider.calls[3][1],
    }

    assert '"file_path": "src/build.py"' in user_prompt
    assert "The build reads settings.json before compilation." in user_prompt
    assert json.loads(json.dumps(payload))["tools"] == []


def test_returned_tool_call_during_finalization_is_not_executed_and_retries_as_text():
    tool = StableEvidenceTool()
    attempted_call = AgentResponse(
        message=AgentMessage(
            role=MessageRole.ASSISTANT,
            tool_calls=[ToolCall("blocked-final-call", "get_evidence", {"evidence_id": "EV-000001"})],
        ),
        finish_reason=FinishReason.TOOL_CALLS,
        raw_finish_reason="tool_calls",
    )
    provider = FinalizerProvider([attempted_call, _final_response()])
    state = _initial_state()

    result = AgentOrchestrator(provider, _executor(tool)).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert result.finalization_tool_call_errors == 1
    assert result.finalization_retry_count == 1
    assert tool.calls == 1
    assert provider.calls[3][1] == []
    assert provider.calls[4][1] == []
    assert "get_evidence" not in provider.calls[4][0][0].content
