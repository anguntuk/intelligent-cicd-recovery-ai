"""Configurable provider transport retries and per-call usage telemetry."""

from __future__ import annotations

import os
import random
import time
from dataclasses import dataclass
from typing import Callable, Sequence

from agent_framework.core.models import AgentMessage, AgentResponse, ToolDefinition
from agent_framework.providers.base import LLMProvider
from agent_framework.providers.errors import ProviderError, normalize_provider_exception


@dataclass(frozen=True)
class RetryPolicy:
    """Bounded retries for one provider request, not for the agent investigation."""

    max_retries: int = 2
    base_delay_seconds: float = 0.5
    max_delay_seconds: float = 30.0
    jitter_fraction: float = 0.15

    def __post_init__(self) -> None:
        if type(self.max_retries) is not int or self.max_retries < 0:
            raise ValueError("max_retries must be a non-negative integer")
        if self.base_delay_seconds < 0 or self.max_delay_seconds <= 0:
            raise ValueError("Retry delays must be non-negative and max_delay positive")
        if not 0 <= self.jitter_fraction <= 1:
            raise ValueError("jitter_fraction must be between 0 and 1")

    @classmethod
    def from_environment(cls) -> "RetryPolicy":
        return cls(
            max_retries=int(os.getenv("AGENT_PROVIDER_MAX_RETRIES", "2")),
            base_delay_seconds=float(os.getenv("AGENT_PROVIDER_RETRY_BASE_SECONDS", "0.5")),
            max_delay_seconds=float(os.getenv("AGENT_PROVIDER_RETRY_MAX_SECONDS", "30")),
            jitter_fraction=float(os.getenv("AGENT_PROVIDER_RETRY_JITTER", "0.15")),
        )

    def delay_for(
        self,
        error: ProviderError,
        retry_number: int,
        *,
        random_value: float | None = None,
    ) -> float | None:
        if error.retry_after_seconds is not None:
            # Provider-directed retry delays are authoritative. max_delay_seconds
            # only caps locally calculated fallback backoff, not Retry-After.
            return max(0.0, error.retry_after_seconds)

        exponential = min(
            self.max_delay_seconds,
            self.base_delay_seconds * (2 ** max(0, retry_number - 1)),
        )
        if self.jitter_fraction:
            value = random.random() if random_value is None else random_value
            spread = exponential * self.jitter_fraction
            exponential = max(0.0, exponential - spread + (2 * spread * value))
        return min(self.max_delay_seconds, exponential)


@dataclass
class ProviderMetrics:
    requests: int = 0
    transport_attempts: int = 0
    retries: int = 0
    rate_limit_errors: int = 0
    quota_exhaustions: int = 0
    request_size_errors: int = 0
    context_window_errors: int = 0
    unavailable_errors: int = 0
    authentication_errors: int = 0
    last_error_category: str | None = None


class ResilientLLMProvider(LLMProvider):
    """Provider-independent retry wrapper around any LLMProvider adapter."""

    def __init__(
        self,
        provider: LLMProvider,
        retry_policy: RetryPolicy | None = None,
        *,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.provider = provider
        self.retry_policy = retry_policy or RetryPolicy.from_environment()
        self.sleeper = sleeper
        self.metrics = ProviderMetrics()
        self.last_call_metrics: dict[str, int | str | None] = {}

    def __getattr__(self, name: str):
        # Preserve adapter capabilities/configuration for existing orchestrator
        # code while keeping the orchestration interface provider-neutral.
        return getattr(self.provider, name)

    @property
    def provider_name(self) -> str:
        return getattr(self.provider, "provider_name", type(self.provider).__name__)

    @property
    def capabilities(self):
        return self.provider.capabilities

    @property
    def model(self) -> str:
        return getattr(self.provider, "model", "unknown")

    def generate_response(
        self,
        messages: Sequence[AgentMessage],
        tools: Sequence[ToolDefinition] | None = None,
    ) -> AgentResponse:
        self.metrics.requests += 1
        call_attempts = 0
        call_retries = 0
        category_counts: dict[str, int] = {}

        while True:
            call_attempts += 1
            self.metrics.transport_attempts += 1
            try:
                response = self.provider.generate_response(messages=messages, tools=tools)
                self.metrics.last_error_category = None
                self.last_call_metrics = {
                    "transport_attempts": call_attempts,
                    "retries": call_retries,
                    "rate_limit_errors": category_counts.get("rate_limit", 0),
                    "quota_exhaustions": category_counts.get("quota_exhausted", 0),
                    "request_size_errors": category_counts.get("request_too_large", 0),
                    "context_window_errors": category_counts.get("context_window_exceeded", 0),
                    "unavailable_errors": category_counts.get("unavailable", 0),
                    "authentication_errors": category_counts.get("authentication", 0),
                    "last_error_category": None,
                }
                return response
            except Exception as exc:
                error = normalize_provider_exception(
                    exc,
                    provider=self.provider_name,
                )
                category = error.category.value
                category_counts[category] = category_counts.get(category, 0) + 1
                self.metrics.last_error_category = category
                if error.category.value == "rate_limit":
                    self.metrics.rate_limit_errors += 1
                elif error.category.value == "quota_exhausted":
                    self.metrics.quota_exhaustions += 1
                elif error.category.value == "request_too_large":
                    self.metrics.request_size_errors += 1
                elif error.category.value == "context_window_exceeded":
                    self.metrics.context_window_errors += 1
                elif error.category.value == "unavailable":
                    self.metrics.unavailable_errors += 1
                elif error.category.value == "authentication":
                    self.metrics.authentication_errors += 1

                retry_number = call_attempts
                # Do not work around exhausted token capacity or account quota.
                # Report the provider's own reason. Request-rate limits (RPM),
                # network errors, timeouts and temporary outages may still use
                # the small transport retry policy.
                token_capacity_exhausted = (
                    error.category.value == "rate_limit" and error.limit_kind == "tpm"
                )
                quota_exhausted = error.category.value == "quota_exhausted"
                can_retry = (
                    error.retryable
                    and not token_capacity_exhausted
                    and not quota_exhausted
                    and retry_number <= self.retry_policy.max_retries
                )
                delay = (
                    self.retry_policy.delay_for(error, retry_number)
                    if can_retry else None
                )
                if delay is None:
                    self.last_call_metrics = {
                        "transport_attempts": call_attempts,
                        "retries": call_retries,
                        "rate_limit_errors": category_counts.get("rate_limit", 0),
                        "quota_exhaustions": category_counts.get("quota_exhausted", 0),
                        "request_size_errors": category_counts.get("request_too_large", 0),
                        "context_window_errors": category_counts.get("context_window_exceeded", 0),
                        "unavailable_errors": category_counts.get("unavailable", 0),
                        "authentication_errors": category_counts.get("authentication", 0),
                        "last_error_category": category,
                    }
                    raise error from exc

                call_retries += 1
                self.metrics.retries += 1
                self.sleeper(delay)
