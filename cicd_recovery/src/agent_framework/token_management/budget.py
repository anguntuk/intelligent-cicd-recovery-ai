"""Token-budget assessment and optional context-window preflight."""

from __future__ import annotations

import os
from dataclasses import dataclass
from collections.abc import Sequence
from typing import Any

from agent_framework.core.models import AgentMessage, ToolDefinition
from agent_framework.providers.base import ProviderCapabilities
from agent_framework.token_management.estimator import TokenEstimator


@dataclass(frozen=True)
class TokenBudgetSnapshot:
    estimated_message_tokens: int
    estimated_tool_schema_tokens: int
    estimated_input_tokens: int
    output_reserve_tokens: int
    estimated_total_reserved_tokens: int
    context_window_tokens: int | None
    estimated_input_capacity: int | None
    needs_compaction: bool
    estimation_method: str


class TokenBudgetManager:
    """Estimate each model request and preflight only when a context size is known.

    No investigation/tool-call ceilings are enforced here. The manager only
    helps avoid avoidable context-window failures and reports estimates.
    """

    def __init__(
        self,
        *,
        estimator: TokenEstimator | None = None,
        context_window_tokens: int | None = None,
        output_reserve_tokens: int | None = None,
        safety_margin_tokens: int = 512,
        target_utilization: float = 0.90,
    ) -> None:
        if context_window_tokens is not None and context_window_tokens < 1:
            raise ValueError("context_window_tokens must be positive when provided")
        if output_reserve_tokens is not None and output_reserve_tokens < 1:
            raise ValueError("output_reserve_tokens must be positive when provided")
        if safety_margin_tokens < 0:
            raise ValueError("safety_margin_tokens cannot be negative")
        if not 0 < target_utilization <= 1:
            raise ValueError("target_utilization must be in (0, 1]")
        self.estimator = estimator or TokenEstimator()
        self.context_window_tokens = context_window_tokens
        self.output_reserve_tokens = output_reserve_tokens
        self.safety_margin_tokens = safety_margin_tokens
        self.target_utilization = target_utilization

    @classmethod
    def from_provider(cls, provider: Any) -> "TokenBudgetManager":
        capabilities = getattr(provider, "capabilities", ProviderCapabilities())
        context_window = getattr(capabilities, "context_window_tokens", None)
        configured_window = os.getenv("AGENT_MODEL_CONTEXT_TOKENS")
        if configured_window:
            context_window = int(configured_window)
        output_reserve = getattr(provider, "max_completion_tokens", None)
        env_output_reserve = os.getenv("AGENT_OUTPUT_RESERVE_TOKENS")
        if env_output_reserve:
            output_reserve = int(env_output_reserve)
        return cls(
            context_window_tokens=context_window,
            output_reserve_tokens=output_reserve,
            safety_margin_tokens=int(os.getenv("AGENT_CONTEXT_SAFETY_MARGIN_TOKENS", "512")),
            target_utilization=float(os.getenv("AGENT_CONTEXT_TARGET_UTILIZATION", "0.90")),
        )

    def assess(
        self,
        messages: Sequence[AgentMessage],
        tools: Sequence[ToolDefinition] | None = None,
        provider: Any | None = None,
    ) -> TokenBudgetSnapshot:
        message_tokens, tool_tokens, method = self.estimator.estimate(
            messages, tools, provider
        )
        input_tokens = message_tokens + tool_tokens
        output_reserve = self.output_reserve_tokens
        if output_reserve is None:
            output_reserve = int(getattr(provider, "max_completion_tokens", 0) or 0)
        context_window = self.context_window_tokens
        capacity = None
        needs_compaction = False
        if context_window is not None:
            usable_context = int(context_window * self.target_utilization)
            capacity = max(0, usable_context - output_reserve - self.safety_margin_tokens)
            needs_compaction = input_tokens > capacity
        return TokenBudgetSnapshot(
            estimated_message_tokens=message_tokens,
            estimated_tool_schema_tokens=tool_tokens,
            estimated_input_tokens=input_tokens,
            output_reserve_tokens=output_reserve,
            estimated_total_reserved_tokens=input_tokens + output_reserve,
            context_window_tokens=context_window,
            estimated_input_capacity=capacity,
            needs_compaction=needs_compaction,
            estimation_method=method,
        )
