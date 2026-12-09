from agent_framework.providers.errors import (
    ProviderErrorCategory,
    normalize_provider_exception,
)


class FakeHTTPError(RuntimeError):
    def __init__(self, status_code, message, headers=None):
        super().__init__(message)
        self.status_code = status_code
        self.response = type("Response", (), {"status_code": status_code, "headers": headers or {}})()


def test_normalizes_tpm_capacity_exhaustion_without_retrying():
    error = normalize_provider_exception(
        FakeHTTPError(
            429,
            "Rate limit reached on tokens per minute. Limit 8000, Used 4197, Requested 3870. Please try again in 502.5ms.",
        ),
        provider="example",
    )

    assert error.category == ProviderErrorCategory.RATE_LIMIT
    assert error.retryable is False
    assert error.limit_kind == "tpm"
    assert error.limit == 8000
    assert error.used == 4197
    assert error.requested == 3870
    assert error.retry_after_seconds == 0.5025


def test_daily_quota_exhaustion_is_not_retried():
    error = normalize_provider_exception(
        FakeHTTPError(429, "Daily quota exhausted: tokens per day limit reached"),
        provider="example",
    )
    assert error.category == ProviderErrorCategory.QUOTA_EXHAUSTED
    assert error.retryable is False
    assert error.limit_kind == "quota"


def test_request_size_and_context_window_are_distinct():
    oversized = normalize_provider_exception(
        FakeHTTPError(413, "Request body too large"), provider="example"
    )
    context = normalize_provider_exception(
        FakeHTTPError(400, "context_length_exceeded: maximum context length reached"),
        provider="example",
    )
    assert oversized.category == ProviderErrorCategory.REQUEST_TOO_LARGE
    assert context.category == ProviderErrorCategory.CONTEXT_WINDOW_EXCEEDED
    assert not oversized.retryable
    assert not context.retryable


def test_authentication_and_unavailable_errors_are_classified():
    auth = normalize_provider_exception(
        FakeHTTPError(401, "Invalid API key"), provider="example"
    )
    unavailable = normalize_provider_exception(
        FakeHTTPError(503, "Service temporarily unavailable"), provider="example"
    )
    assert auth.category == ProviderErrorCategory.AUTHENTICATION
    assert auth.retryable is False
    assert unavailable.category == ProviderErrorCategory.UNAVAILABLE
    assert unavailable.retryable is True


def test_retry_after_header_is_read():
    error = normalize_provider_exception(
        FakeHTTPError(429, "Too many requests", headers={"Retry-After": "1.25"}),
        provider="example",
    )
    assert error.retry_after_seconds == 1.25


def test_request_rate_limit_remains_retryable():
    error = normalize_provider_exception(
        FakeHTTPError(
            429,
            "Too many requests. Please try again in 500ms.",
        ),
        provider="example",
    )
    assert error.category == ProviderErrorCategory.RATE_LIMIT
    assert error.limit_kind == "request"
    assert error.retryable is True
    assert error.retry_after_seconds == 0.5
