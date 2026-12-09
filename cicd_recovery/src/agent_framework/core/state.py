from dataclasses import dataclass, field
from enum import Enum

from agent_framework.core.models import AgentMessage


class AgentStatus(str, Enum):
    RUNNING = "running"
    COMPLETED = "completed"
    STOPPED = "stopped"


@dataclass
class AgentState:
    messages: list[AgentMessage] = field(default_factory=list)
    iteration: int = 0
    status: AgentStatus = AgentStatus.RUNNING
    final_answer: str | None = None
    stop_reason: str | None = None
    finalization_reason: str | None = None

    # Per-investigation telemetry. These are counters, not stopping limits.
    tool_calls_requested: int = 0
    tool_executions: int = 0
    tool_cache_hits: int = 0
    tool_no_progress_guard_events: int = 0
    tool_failures: int = 0
    tool_rejections: int = 0
    no_progress_events: int = 0
    provider_request_attempts: int = 0
    provider_size_errors: int = 0
    provider_completion_budget_adjustments: int = 0
    provider_tpm_limit: int | None = None
    last_requested_tokens: int | None = None
    max_completion_tokens_per_response: int | None = None
    context_compactions: int = 0
    context_compaction_strength: int = 0
    last_prompt_characters: int = 0
    last_tool_schema_characters: int = 0
    last_request_characters: int = 0
    last_finish_reason: str | None = None
    last_response_content_characters: int = 0
    last_response_reasoning_characters: int = 0
    empty_response_events: int = 0
    empty_response_retries: int = 0
    finalization_tool_call_errors: int = 0
    finalization_retry_count: int = 0
    finalization_fallback_used: bool = False
    last_finalization_error: str | None = None
    last_provider_error_category: str | None = None
    tool_result_characters: int = 0
    evidence_records: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    # Provider-neutral transport/runtime telemetry. These metrics do not limit
    # investigation depth or the number of tool calls.
    provider_transport_attempts: int = 0
    provider_transport_retries: int = 0
    provider_rate_limit_errors: int = 0
    provider_quota_exhaustions: int = 0
    provider_request_size_errors: int = 0
    provider_context_window_errors: int = 0
    provider_unavailable_errors: int = 0
    provider_authentication_errors: int = 0
    estimated_message_tokens: int = 0
    estimated_tool_schema_tokens: int = 0
    estimated_input_tokens: int = 0
    estimated_total_reserved_tokens: int = 0
    configured_context_window_tokens: int | None = None
    token_estimation_method: str | None = None
    tool_schema_profile: str | None = None

    def add_message(self, message: AgentMessage) -> None:
        self.messages.append(message)

    def complete(self, answer: str) -> None:
        self.status = AgentStatus.COMPLETED
        self.final_answer = answer

    def stop(self, reason: str) -> None:
        self.status = AgentStatus.STOPPED
        self.stop_reason = reason
