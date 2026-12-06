import json

from agent_framework.core.evidence_store import EvidenceStore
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
from agent_framework.tools.evidence_tools import GetEvidenceTool, ListEvidenceTool
from agent_framework.tools.executor import ToolExecutor
from agent_framework.tools.registry import ToolRegistry


class LargeOutputTool(BaseTool):
    def __init__(self):
        super().__init__(
            name="large_output",
            description="Returns a long deterministic test result",
            parameters_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            access_level=ToolAccessLevel.READ_ONLY,
            cacheable=True,
        )

    def execute(self, arguments):
        return {"contents": "valuable-evidence " * 1500}


class ProviderWithTPMRetry:
    def __init__(self):
        self.calls = 0
        self.request_sizes = []

    def generate_response(self, messages, tools=None):
        self.calls += 1
        self.request_sizes.append(sum(len(message.content or "") for message in messages))
        if self.calls == 1:
            return AgentResponse(
                message=AgentMessage(
                    role=MessageRole.ASSISTANT,
                    tool_calls=[ToolCall("call-1", "large_output", {})],
                ),
                finish_reason=FinishReason.TOOL_CALLS,
            )
        if self.calls == 2:
            raise RuntimeError(
                "Error code: 413 - Request too large for model; "
                "tokens per minute (TPM): Limit 8000, Requested 8657"
            )
        return AgentResponse(
            message=AgentMessage(
                role=MessageRole.ASSISTANT,
                content="The evidence was retained and the request was compacted.",
            ),
            finish_reason=FinishReason.STOP,
        )


def test_orchestrator_compacts_after_provider_tpm_error_and_retries():
    registry = ToolRegistry()
    registry.register(LargeOutputTool())
    evidence_store = EvidenceStore()
    registry.register(ListEvidenceTool(evidence_store))
    registry.register(GetEvidenceTool(evidence_store))
    executor = ToolExecutor(registry=registry, policy=SafetyPolicy())
    provider = ProviderWithTPMRetry()
    state = AgentState(messages=[
        AgentMessage(role=MessageRole.SYSTEM, content="system rules"),
        AgentMessage(role=MessageRole.USER, content="Investigate this issue."),
    ])

    result = AgentOrchestrator(
        provider=provider,
        executor=executor,
        evidence_store=evidence_store,
    ).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert provider.calls == 3
    assert result.provider_size_errors == 1
    assert result.context_compactions >= 1
    assert result.provider_request_attempts == 3
    # One tool result plus the original failure context preserved when compacting.
    assert result.evidence_records == 2
    assert provider.request_sizes[2] < provider.request_sizes[1]
    tool_message = next(message for message in result.messages if message.role == MessageRole.TOOL)
    tool_payload = json.loads(tool_message.content)
    assert tool_payload["evidence_ref"].startswith("EV-")
    assert tool_payload["output"]["truncated_for_model_context"] is True
    full_result = evidence_store.get_page(tool_payload["evidence_ref"], line_count=10)
    assert "valuable-evidence" in full_result["content"]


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


def test_orchestrator_adjusts_per_response_budget_before_compacting_context():
    class AdaptiveTPMProvider:
        def __init__(self):
            from agent_framework.providers.groq_provider import GroqProvider

            self.max_completion_tokens = 4096
            self.calls = 0
            self._adapter = GroqProvider(
                model="test-model",
                client=object(),
                max_completion_tokens=4096,
            )

        def adapt_completion_budget_for_error(self, error):
            adjustment = self._adapter.adapt_completion_budget_for_error(error)
            if adjustment:
                self.max_completion_tokens = adjustment["new_completion_tokens"]
            return adjustment

        def generate_response(self, messages, tools=None):
            self.calls += 1
            if self.calls == 1:
                return AgentResponse(
                    message=AgentMessage(
                        role=MessageRole.ASSISTANT,
                        content="A concise diagnosis based on current evidence.",
                    ),
                    finish_reason=FinishReason.STOP,
                )
            raise AssertionError("The simple response should complete the run")

    class FailingThenAdaptiveProvider(AdaptiveTPMProvider):
        def generate_response(self, messages, tools=None):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError(
                    "Request too large for model on tokens per minute (TPM): "
                    "Limit 8000, Requested 8657"
                )
            return AgentResponse(
                message=AgentMessage(
                    role=MessageRole.ASSISTANT,
                    content="The compacted request completed successfully.",
                ),
                finish_reason=FinishReason.STOP,
            )

    registry = ToolRegistry()
    provider = FailingThenAdaptiveProvider()
    state = AgentState(messages=[
        AgentMessage(role=MessageRole.SYSTEM, content="system rules"),
        AgentMessage(role=MessageRole.USER, content="Investigate this failure."),
    ])

    result = AgentOrchestrator(
        provider=provider,
        executor=ToolExecutor(registry=registry, policy=SafetyPolicy()),
    ).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert result.provider_size_errors == 1
    assert result.provider_completion_budget_adjustments == 1
    assert result.context_compactions == 0
    assert result.provider_tpm_limit == 8000
    assert result.last_requested_tokens == 8657
    assert result.max_completion_tokens_per_response == provider.max_completion_tokens
    assert provider.max_completion_tokens < 4096
