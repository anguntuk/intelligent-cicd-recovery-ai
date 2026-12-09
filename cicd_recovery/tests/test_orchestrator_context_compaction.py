from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    FinishReason,
    MessageRole,
)
from agent_framework.core.orchestrator import AgentOrchestrator
from agent_framework.core.state import AgentState, AgentStatus
from agent_framework.safety.policy import SafetyPolicy
from agent_framework.tools.executor import ToolExecutor
from agent_framework.tools.registry import ToolRegistry


def test_tpm_rate_limit_is_not_treated_as_a_prompt_compaction_error():
    from agent_framework.providers.errors import (
        ProviderError,
        ProviderErrorCategory,
        ProviderErrorDetails,
    )

    error = ProviderError(
        "TPM rate limit",
        details=ProviderErrorDetails(
            provider="test",
            category=ProviderErrorCategory.RATE_LIMIT,
            limit_kind="tpm",
            limit=8000,
            used=7804,
            requested=4478,
            retryable=True,
        ),
    )
    assert not AgentOrchestrator._is_request_compaction_error(error)


def test_actual_model_context_error_triggers_evidence_preserving_compaction():
    from agent_framework.providers.errors import (
        ProviderError,
        ProviderErrorCategory,
        ProviderErrorDetails,
    )

    class ContextLimitedProvider:
        def __init__(self):
            self.calls = []

        def generate_response(self, messages, tools=None):
            self.calls.append(list(messages))
            if len(self.calls) == 1:
                raise ProviderError(
                    "Model context window exceeded",
                    details=ProviderErrorDetails(
                        provider="test",
                        category=ProviderErrorCategory.CONTEXT_WINDOW_EXCEEDED,
                        retryable=False,
                    ),
                )
            return AgentResponse(
                message=AgentMessage(
                    role=MessageRole.ASSISTANT,
                    content="The relevant evidence supports the diagnosis.",
                ),
                finish_reason=FinishReason.STOP,
            )

    provider = ContextLimitedProvider()
    initial_context = "Detailed CI failure context and logs. " * 1200
    state = AgentState(messages=[
        AgentMessage(role=MessageRole.SYSTEM, content="Read-only investigation."),
        AgentMessage(role=MessageRole.USER, content=initial_context),
    ])
    result = AgentOrchestrator(
        provider=provider,
        executor=ToolExecutor(registry=ToolRegistry(), policy=SafetyPolicy()),
    ).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert result.context_compactions >= 1
    assert len(provider.calls) == 2
    assert initial_context in provider.calls[0][1].content
    assert "Initial context shortened" in provider.calls[1][1].content or "Investigation context" in provider.calls[1][1].content


def test_orchestrator_continues_final_answer_after_per_response_length():
    class ContinuationProvider:
        def __init__(self):
            self.calls = []

        def generate_response(self, messages, tools=None):
            self.calls.append((messages, tools))
            if len(self.calls) == 1:
                return AgentResponse(
                    message=AgentMessage(
                        role=MessageRole.ASSISTANT,
                        content="Failure summary and evidence.",
                    ),
                    finish_reason=FinishReason.LENGTH,
                )
            return AgentResponse(
                message=AgentMessage(
                    role=MessageRole.ASSISTANT,
                    content="Recommended fix and validation steps.",
                ),
                finish_reason=FinishReason.STOP,
            )

    registry = ToolRegistry()
    executor = ToolExecutor(registry=registry, policy=SafetyPolicy())
    provider = ContinuationProvider()
    state = AgentState(messages=[
        AgentMessage(role=MessageRole.SYSTEM, content="system rules"),
        AgentMessage(role=MessageRole.USER, content="Investigate this issue."),
    ])

    result = AgentOrchestrator(provider=provider, executor=executor).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert result.final_answer == (
        "Failure summary and evidence.\n\nRecommended fix and validation steps."
    )
    assert len(provider.calls) == 2
    assert provider.calls[1][1] == []
