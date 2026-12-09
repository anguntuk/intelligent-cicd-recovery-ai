from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    FinishReason,
    MessageRole,
    ToolCall,
)
from agent_framework.core.orchestrator import AgentOrchestrator
from agent_framework.core.state import AgentState, AgentStatus
from agent_framework.providers.base import LLMProvider, ProviderCapabilities
from agent_framework.safety.policy import SafetyPolicy, ToolAccessLevel
from agent_framework.tools.base import BaseTool
from agent_framework.tools.executor import ToolExecutor
from agent_framework.tools.registry import ToolRegistry


class StaticTool(BaseTool):
    def __init__(self, name, output=None):
        super().__init__(
            name=name,
            description=f"Tool {name}",
            parameters_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            access_level=ToolAccessLevel.READ_ONLY,
        )
        self.output = output if output is not None else {"ok": True}

    def execute(self, arguments):
        return self.output


class CapturingProvider(LLMProvider):
    provider_name = "test"
    model = "test-model"

    def __init__(self, responses, context_window_tokens=None):
        self.responses = list(responses)
        self.calls = []
        self._capabilities = ProviderCapabilities(
            supports_tools=True,
            context_window_tokens=context_window_tokens,
        )

    @property
    def capabilities(self):
        return self._capabilities

    def generate_response(self, messages, tools=None):
        self.calls.append((list(messages), list(tools or [])))
        if not self.responses:
            raise AssertionError("No response configured")
        return self.responses.pop(0)


def test_evidence_tool_schemas_are_added_only_after_a_large_result():
    registry = ToolRegistry()
    registry.register(StaticTool("large_source_tool", {"text": "source detail " * 200}))
    registry.register(StaticTool("list_evidence"))
    registry.register(StaticTool("get_evidence"))
    executor = ToolExecutor(registry, SafetyPolicy())
    provider = CapturingProvider([
        AgentResponse(
            message=AgentMessage(
                role=MessageRole.ASSISTANT,
                tool_calls=[ToolCall("c1", "large_source_tool", {})],
            ),
            finish_reason=FinishReason.TOOL_CALLS,
        ),
        AgentResponse(
            message=AgentMessage(role=MessageRole.ASSISTANT, content="Diagnosis complete."),
            finish_reason=FinishReason.STOP,
        ),
    ])

    state = AgentState(messages=[
        AgentMessage(role=MessageRole.SYSTEM, content="Investigate safely."),
        AgentMessage(role=MessageRole.USER, content="Investigate the failure."),
    ])
    result = AgentOrchestrator(
        provider,
        executor,
        inline_result_chars=500,
    ).run(state)

    assert result.status == AgentStatus.COMPLETED
    first_names = {tool.name for tool in provider.calls[0][1]}
    second_names = {tool.name for tool in provider.calls[1][1]}
    assert "get_evidence" not in first_names
    assert "list_evidence" not in first_names
    assert "get_evidence" in second_names
    assert "list_evidence" in second_names


def test_token_estimates_are_observability_only_and_do_not_preflight_compact():
    registry = ToolRegistry()
    provider = CapturingProvider([
        AgentResponse(
            message=AgentMessage(role=MessageRole.ASSISTANT, content="Diagnosis complete."),
            finish_reason=FinishReason.STOP,
        ),
    ], context_window_tokens=1200)
    executor = ToolExecutor(registry, SafetyPolicy())
    original_text = "Detailed CI log and context. " * 1200
    state = AgentState(messages=[
        AgentMessage(role=MessageRole.SYSTEM, content="System guidance."),
        AgentMessage(role=MessageRole.USER, content=original_text),
    ])

    result = AgentOrchestrator(provider, executor).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert result.context_compactions == 0
    assert result.estimated_input_tokens > 0
    assert result.token_estimation_method
    sent_messages = provider.calls[0][0]
    assert original_text in sent_messages[1].content


def test_large_prompt_is_not_rejected_by_an_application_token_budget():
    registry = ToolRegistry()
    provider = CapturingProvider([
        AgentResponse(
            message=AgentMessage(role=MessageRole.ASSISTANT, content="Done."),
            finish_reason=FinishReason.STOP,
        ),
    ])
    state = AgentState(messages=[
        AgentMessage(role=MessageRole.USER, content="A" * 30000),
    ])

    result = AgentOrchestrator(provider, ToolExecutor(registry, SafetyPolicy())).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert result.context_compactions == 0
    assert len(provider.calls[0][0][0].content) == 30000
