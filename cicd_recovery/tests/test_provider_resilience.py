from collections import deque

import pytest

from agent_framework.core.models import AgentMessage, AgentResponse, FinishReason, MessageRole
from agent_framework.providers.base import LLMProvider
from agent_framework.providers.errors import ProviderError, ProviderErrorCategory
from agent_framework.providers.resilience import ResilientLLMProvider, RetryPolicy


class SequenceProvider(LLMProvider):
    provider_name = "test"
    model = "test-model"

    def __init__(self, outcomes):
        self.outcomes = deque(outcomes)

    def generate_response(self, messages, tools=None):
        outcome = self.outcomes.popleft()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def response(text="ok"):
    return AgentResponse(
        message=AgentMessage(role=MessageRole.ASSISTANT, content=text),
        finish_reason=FinishReason.STOP,
    )


def test_reports_tpm_capacity_exhaustion_without_retrying():
    class TPMError(RuntimeError):
        status_code = 429

    provider = SequenceProvider([
        TPMError(
            "Rate limit reached on tokens per minute (TPM): "
            "Limit 8000, Used 7804, Requested 4478. Please try again in 32s"
        ),
        response("must not be called"),
    ])
    delays = []
    resilient = ResilientLLMProvider(
        provider,
        RetryPolicy(max_retries=5, base_delay_seconds=0.5, jitter_fraction=0),
        sleeper=delays.append,
    )

    with pytest.raises(ProviderError) as raised:
        resilient.generate_response([
            AgentMessage(role=MessageRole.USER, content="hello")
        ])

    assert raised.value.category == ProviderErrorCategory.RATE_LIMIT
    assert raised.value.limit_kind == "tpm"
    assert raised.value.limit == 8000
    assert raised.value.used == 7804
    assert raised.value.requested == 4478
    assert "tokens per minute" in str(raised.value).casefold()
    assert delays == []
    assert resilient.last_call_metrics["transport_attempts"] == 1
    assert resilient.last_call_metrics["retries"] == 0
    assert resilient.last_call_metrics["rate_limit_errors"] == 1


def test_request_rate_limit_can_retry_when_provider_supplies_retry_after():
    class RequestRateLimit(RuntimeError):
        status_code = 429

    provider = SequenceProvider([
        RequestRateLimit("Rate limit reached for requests. Please try again in 502ms"),
        response("recovered"),
    ])
    delays = []
    resilient = ResilientLLMProvider(
        provider,
        RetryPolicy(max_retries=2, base_delay_seconds=0.5, jitter_fraction=0),
        sleeper=delays.append,
    )

    result = resilient.generate_response([
        AgentMessage(role=MessageRole.USER, content="hello")
    ])

    assert result.message.content == "recovered"
    assert delays == [0.502]
    assert resilient.last_call_metrics["transport_attempts"] == 2
    assert resilient.last_call_metrics["retries"] == 1


def test_does_not_retry_quota_exhaustion():
    class QuotaError(RuntimeError):
        status_code = 429

    provider = SequenceProvider([QuotaError("Daily quota exhausted")])
    delays = []
    resilient = ResilientLLMProvider(
        provider,
        RetryPolicy(max_retries=4),
        sleeper=delays.append,
    )

    with pytest.raises(ProviderError) as raised:
        resilient.generate_response([AgentMessage(role=MessageRole.USER, content="hello")])

    assert raised.value.category == ProviderErrorCategory.QUOTA_EXHAUSTED
    assert delays == []
    assert resilient.last_call_metrics["transport_attempts"] == 1


def test_does_not_retry_invalid_request_or_request_size_errors():
    provider = SequenceProvider([RuntimeError("Request body too large")])
    resilient = ResilientLLMProvider(
        provider,
        RetryPolicy(max_retries=3),
        sleeper=lambda _: pytest.fail("request-size errors should be compacted, not retried here"),
    )
    with pytest.raises(ProviderError) as raised:
        resilient.generate_response([AgentMessage(role=MessageRole.USER, content="hello")])
    assert raised.value.category == ProviderErrorCategory.REQUEST_TOO_LARGE


def test_provider_retry_after_is_respected_even_when_above_fallback_backoff_cap():
    class DelayedRateLimit(RuntimeError):
        status_code = 429

    provider = SequenceProvider([
        DelayedRateLimit("Rate limit; retry after 120 seconds"),
        response("recovered after provider window reset"),
    ])
    delays = []
    resilient = ResilientLLMProvider(
        provider,
        RetryPolicy(max_retries=3, max_delay_seconds=10),
        sleeper=delays.append,
    )

    result = resilient.generate_response([
        AgentMessage(role=MessageRole.USER, content="hello")
    ])
    assert result.message.content == "recovered after provider window reset"
    assert delays == [120.0]
    assert resilient.last_call_metrics["retries"] == 1
