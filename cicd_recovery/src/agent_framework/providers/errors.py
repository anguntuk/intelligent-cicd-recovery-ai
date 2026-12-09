"""Provider-neutral error contract for the agent runtime.

Provider adapters should translate SDK-specific exceptions into these types.
The orchestration layer must never need to inspect provider-specific text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from enum import Enum
from typing import Any


class ProviderErrorCategory(str, Enum):
    RATE_LIMIT = "rate_limit"
    QUOTA_EXHAUSTED = "quota_exhausted"
    REQUEST_TOO_LARGE = "request_too_large"
    CONTEXT_WINDOW_EXCEEDED = "context_window_exceeded"
    AUTHENTICATION = "authentication"
    AUTHORIZATION = "authorization"
    INVALID_REQUEST = "invalid_request"
    UNAVAILABLE = "unavailable"
    TIMEOUT = "timeout"
    NETWORK = "network"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ProviderErrorDetails:
    provider: str
    category: ProviderErrorCategory
    status_code: int | None = None
    provider_code: str | None = None
    retry_after_seconds: float | None = None
    limit_kind: str | None = None
    limit: int | None = None
    used: int | None = None
    requested: int | None = None
    retryable: bool = False


class ProviderError(RuntimeError):
    """Normalized provider failure with safe, provider-independent metadata."""

    def __init__(
        self,
        message: str,
        *,
        details: ProviderErrorDetails,
    ) -> None:
        super().__init__(message)
        self.details = details
        self.provider = details.provider
        self.category = details.category
        self.status_code = details.status_code
        self.provider_code = details.provider_code
        self.retry_after_seconds = details.retry_after_seconds
        self.limit_kind = details.limit_kind
        self.limit = details.limit
        self.used = details.used
        self.requested = details.requested
        self.retryable = details.retryable


def _response_metadata(exc: Exception) -> tuple[int | None, dict[str, str], str | None]:
    response = getattr(exc, "response", None)
    status = getattr(exc, "status_code", None)
    headers: dict[str, str] = {}
    if response is not None:
        status = status or getattr(response, "status_code", None)
        raw_headers = getattr(response, "headers", None)
        if raw_headers is not None:
            try:
                headers = {str(k).casefold(): str(v) for k, v in raw_headers.items()}
            except Exception:
                headers = {}
    if not isinstance(status, int):
        status = None
    code = getattr(exc, "code", None)
    if code is None:
        body = getattr(exc, "body", None)
        if isinstance(body, dict):
            error_body = body.get("error")
            if isinstance(error_body, dict):
                code = error_body.get("code")
    return status, headers, str(code) if code is not None else None


def _parse_retry_after(message: str, headers: dict[str, str]) -> float | None:
    raw = headers.get("retry-after")
    if raw:
        try:
            return max(0.0, float(raw.strip()))
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(raw)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass

    # Provider messages commonly express delays as 502.5ms, 2s or 1.2 seconds.
    match = re.search(
        r"(?:try again|retry)(?: in| after)\s*(\d+(?:\.\d+)?)\s*(ms|milliseconds?|s|sec(?:onds?)?)",
        message,
        flags=re.IGNORECASE,
    )
    if match:
        value = float(match.group(1))
        unit = match.group(2).casefold()
        return value / 1000.0 if unit.startswith("m") else value

    for header_name in (
        "x-ratelimit-reset-tokens",
        "x-ratelimit-reset-requests",
        "retry-after-ms",
    ):
        raw = headers.get(header_name)
        if not raw:
            continue
        try:
            value = float(raw.strip().removesuffix("s"))
            if header_name.endswith("-ms"):
                value /= 1000.0
            return max(0.0, value)
        except ValueError:
            continue
    return None


def _parse_limit_values(message: str) -> tuple[int | None, int | None, int | None]:
    patterns = {
        "limit": r"\bLimit\s*[:=]?\s*([\d,]+)",
        "used": r"\bUsed\s*[:=]?\s*([\d,]+)",
        "requested": r"\bRequested\s*[:=]?\s*([\d,]+)",
    }
    parsed: dict[str, int | None] = {}
    for name, pattern in patterns.items():
        match = re.search(pattern, message, flags=re.IGNORECASE)
        if not match:
            parsed[name] = None
            continue
        try:
            parsed[name] = int(match.group(1).replace(",", ""))
        except ValueError:
            parsed[name] = None
    return parsed["limit"], parsed["used"], parsed["requested"]


def _safe_message(message: str) -> str:
    """Redact common credential forms and bound provider text in diagnostics."""
    value = re.sub(r"(?i)Bearer\s+[A-Za-z0-9._~+/-]+=*", "Bearer [REDACTED]", message)
    value = re.sub(r"\b(gsk_[A-Za-z0-9_-]{12,}|sk-[A-Za-z0-9_-]{12,})\b", "[REDACTED]", value)
    return value[:1200]


def normalize_provider_exception(
    exc: Exception,
    *,
    provider: str = "unknown",
) -> ProviderError:
    """Convert an SDK/network exception to a stable provider error category."""
    if isinstance(exc, ProviderError):
        return exc

    message = str(exc) or type(exc).__name__
    folded = message.casefold()
    status, headers, code = _response_metadata(exc)
    retry_after = _parse_retry_after(message, headers)
    limit, used, requested = _parse_limit_values(message)

    quota_markers = (
        "tokens per day", "per-day quota", "daily quota", "daily limit",
        "quota exhausted", "insufficient credits", "billing limit",
        "payment required", "out of credits",
    )
    if any(marker in folded for marker in quota_markers):
        category = ProviderErrorCategory.QUOTA_EXHAUSTED
        retryable = False
        limit_kind = "quota"
    elif (
        "tokens per minute" in folded
        or re.search(r"\btpm\b", folded)
        or "rate limit" in folded
        or status == 429
    ):
        category = ProviderErrorCategory.RATE_LIMIT
        limit_kind = "tpm" if ("tokens per minute" in folded or re.search(r"\btpm\b", folded)) else "request"
        # TPM exhaustion is reported to the caller as-is. Request-rate limits
        # may use a provider-supplied Retry-After through the simple transport wrapper.
        retryable = limit_kind != "tpm"
    elif (
        "context_length_exceeded" in folded
        or "maximum context length" in folded
        or "context window" in folded
    ):
        category = ProviderErrorCategory.CONTEXT_WINDOW_EXCEEDED
        retryable = False
        limit_kind = None
    elif status == 413 or "request too large" in folded or "request body too large" in folded:
        category = ProviderErrorCategory.REQUEST_TOO_LARGE
        retryable = False
        limit_kind = None
    elif status == 401 or "unauthorized" in folded or "invalid api key" in folded:
        category = ProviderErrorCategory.AUTHENTICATION
        retryable = False
        limit_kind = None
    elif status == 403 or "forbidden" in folded or "permission denied" in folded:
        category = ProviderErrorCategory.AUTHORIZATION
        retryable = False
        limit_kind = None
    elif status == 400 or "invalid_request_error" in folded or "bad request" in folded:
        category = ProviderErrorCategory.INVALID_REQUEST
        retryable = False
        limit_kind = None
    elif status in {408, 504} or "timed out" in folded or "timeout" in folded:
        category = ProviderErrorCategory.TIMEOUT
        retryable = True
        limit_kind = None
    elif status in {500, 502, 503} or "service unavailable" in folded or "temporarily unavailable" in folded:
        category = ProviderErrorCategory.UNAVAILABLE
        retryable = True
        limit_kind = None
    elif any(marker in folded for marker in ("connection reset", "connection refused", "network is unreachable", "temporary failure in name resolution")):
        category = ProviderErrorCategory.NETWORK
        retryable = True
        limit_kind = None
    else:
        category = ProviderErrorCategory.UNKNOWN
        retryable = False
        limit_kind = None

    details = ProviderErrorDetails(
        provider=provider,
        category=category,
        status_code=status,
        provider_code=code,
        retry_after_seconds=retry_after,
        limit_kind=limit_kind,
        limit=limit,
        used=used,
        requested=requested,
        retryable=retryable,
    )
    return ProviderError(_safe_message(message), details=details)
