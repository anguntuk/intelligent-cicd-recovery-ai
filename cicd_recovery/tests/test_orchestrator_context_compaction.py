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
from agent_framework.providers.base import LLMProvider
from agent_framework.providers.errors import (
    ProviderError,
    ProviderErrorCategory,
    ProviderErrorDetails,
)
from agent_framework.providers.resilience import ResilientLLMProvider, RetryPolicy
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


def test_orchestrator_compacts_prompt_before_changing_completion_budget():
    class FailingThenCompactProvider:
        def __init__(self):
            self.max_completion_tokens = 4096
            self.calls = 0
            self.request_chars = []

        @staticmethod
        def parse_tpm_limit_error(error):
            return (8000, 8657)

        def generate_response(self, messages, tools=None):
            self.calls += 1
            self.request_chars.append(sum(len(message.content or "") for message in messages))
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
    provider = FailingThenCompactProvider()
    long_context = "Detailed failure evidence and build output. " * 1800
    conversation = [
        AgentMessage(role=MessageRole.SYSTEM, content="system rules"),
        AgentMessage(role=MessageRole.USER, content=long_context),
    ]
    for index in range(12):
        conversation.extend([
            AgentMessage(
                role=MessageRole.ASSISTANT,
                content=f"Investigation step {index} collected evidence.",
            ),
            AgentMessage(
                role=MessageRole.TOOL,
                name="inspect_file",
                tool_call_id=f"call-{index}",
                content=json.dumps({
                    "tool_name": "inspect_file",
                    "status": "succeeded",
                    "output": {"file_path": f"src/module_{index}.py", "content": "source detail " * 80},
                }),
            ),
        ])
    state = AgentState(messages=conversation)

    result = AgentOrchestrator(
        provider=provider,
        executor=ToolExecutor(registry=registry, policy=SafetyPolicy()),
    ).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert result.provider_size_errors == 1
    assert result.provider_completion_budget_adjustments == 0
    assert result.context_compactions >= 1
    assert result.provider_tpm_limit == 8000
    assert result.last_requested_tokens == 8657
    assert result.max_completion_tokens_per_response == provider.max_completion_tokens
    assert provider.max_completion_tokens == 4096
    assert provider.request_chars[1] < provider.request_chars[0]


def test_orchestrator_handles_normalized_tpm_provider_error_without_unbound_local():
    class NormalizedTPMProvider(LLMProvider):
        provider_name = "test-provider"
        model = "test-model"
        max_completion_tokens = 4096

        def __init__(self):
            self.calls = 0
            self.request_sizes = []

        def generate_response(self, messages, tools=None):
            self.calls += 1
            self.request_sizes.append(
                sum(len(message.content or "") for message in messages)
            )
            if self.calls == 1:
                return AgentResponse(
                    message=AgentMessage(
                        role=MessageRole.ASSISTANT,
                        tool_calls=[ToolCall("call-normalized-tpm", "large_output", {})],
                    ),
                    finish_reason=FinishReason.TOOL_CALLS,
                )
            if self.calls == 2:
                raise ProviderError(
                    "Provider token-per-minute rate limit reached.",
                    details=ProviderErrorDetails(
                        provider="test-provider",
                        category=ProviderErrorCategory.RATE_LIMIT,
                        status_code=429,
                        retry_after_seconds=0.0,
                        limit_kind="tpm",
                        limit=8000,
                        used=4197,
                        requested=3870,
                        retryable=True,
                    ),
                )
            return AgentResponse(
                message=AgentMessage(
                    role=MessageRole.ASSISTANT,
                    content="The investigation continued after TPM-aware compaction.",
                ),
                finish_reason=FinishReason.STOP,
            )

    registry = ToolRegistry()
    registry.register(LargeOutputTool())
    evidence_store = EvidenceStore()
    registry.register(ListEvidenceTool(evidence_store))
    registry.register(GetEvidenceTool(evidence_store))
    provider = ResilientLLMProvider(
        NormalizedTPMProvider(),
        retry_policy=RetryPolicy(max_retries=0),
        sleeper=lambda _: None,
    )
    state = AgentState(messages=[
        AgentMessage(role=MessageRole.SYSTEM, content="system rules"),
        AgentMessage(role=MessageRole.USER, content="Investigate this issue."),
    ])

    result = AgentOrchestrator(
        provider=provider,
        executor=ToolExecutor(registry=registry, policy=SafetyPolicy()),
        evidence_store=evidence_store,
    ).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert provider.calls == 3
    assert result.provider_tpm_limit == 8000
    assert result.last_requested_tokens == 3870
    assert result.provider_size_errors == 0
    assert result.provider_rate_limit_errors == 1
    assert result.context_compactions >= 1
    assert provider.request_sizes[2] < provider.request_sizes[1]
    assert result.final_answer == (
        "The investigation continued after TPM-aware compaction."
    )


def test_orchestrator_handles_normalized_request_size_error_without_tpm_metadata():
    class NormalizedRequestSizeProvider:
        provider_name = "test-provider"
        model = "test-model"
        max_completion_tokens = 4096

        def __init__(self):
            self.calls = 0

        def generate_response(self, messages, tools=None):
            self.calls += 1
            if self.calls == 1:
                return AgentResponse(
                    message=AgentMessage(
                        role=MessageRole.ASSISTANT,
                        tool_calls=[ToolCall("call-size-error", "large_output", {})],
                    ),
                    finish_reason=FinishReason.TOOL_CALLS,
                )
            if self.calls == 2:
                raise ProviderError(
                    "Provider request body is too large.",
                    details=ProviderErrorDetails(
                        provider="test-provider",
                        category=ProviderErrorCategory.REQUEST_TOO_LARGE,
                        status_code=413,
                        retryable=False,
                    ),
                )
            return AgentResponse(
                message=AgentMessage(
                    role=MessageRole.ASSISTANT,
                    content="The investigation continued after request compaction.",
                ),
                finish_reason=FinishReason.STOP,
            )

    registry = ToolRegistry()
    registry.register(LargeOutputTool())
    evidence_store = EvidenceStore()
    registry.register(ListEvidenceTool(evidence_store))
    registry.register(GetEvidenceTool(evidence_store))
    provider = NormalizedRequestSizeProvider()
    state = AgentState(messages=[
        AgentMessage(role=MessageRole.SYSTEM, content="system rules"),
        AgentMessage(role=MessageRole.USER, content="Investigate this issue."),
    ])

    result = AgentOrchestrator(
        provider=provider,
        executor=ToolExecutor(registry=registry, policy=SafetyPolicy()),
        evidence_store=evidence_store,
    ).run(state)

    assert result.status == AgentStatus.COMPLETED
    assert provider.calls == 3
    assert result.provider_size_errors == 1
    assert result.context_compactions >= 1
