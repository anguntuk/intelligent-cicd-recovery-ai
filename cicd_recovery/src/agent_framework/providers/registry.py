"""Provider adapter registry; add new vendor adapters without changing orchestration."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agent_framework.providers.base import LLMProvider


ProviderFactory = Callable[..., LLMProvider]


class ProviderRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, ProviderFactory] = {}

    def register(self, name: str, factory: ProviderFactory) -> None:
        normalized = name.strip().casefold()
        if not normalized:
            raise ValueError("Provider name must not be empty")
        if normalized in self._factories:
            raise ValueError(f"Provider '{normalized}' is already registered")
        if not callable(factory):
            raise TypeError("Provider factory must be callable")
        self._factories[normalized] = factory

    def create(self, name: str, **kwargs: Any) -> LLMProvider:
        normalized = name.strip().casefold()
        factory = self._factories.get(normalized)
        if factory is None:
            available = ", ".join(sorted(self._factories)) or "none"
            raise ValueError(
                f"Provider '{normalized}' is not registered. Available providers: {available}"
            )
        provider = factory(**kwargs)
        if not isinstance(provider, LLMProvider):
            raise TypeError(f"Factory for '{normalized}' did not return an LLMProvider")
        return provider

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._factories))


def build_default_provider_registry() -> ProviderRegistry:
    """Register the adapters currently implemented in this project.

    Groq is the only production adapter presently available. Other providers
    can be registered later without changing AgentOrchestrator.
    """
    from agent_framework.providers.groq_provider import GroqProvider

    registry = ProviderRegistry()
    registry.register("groq", lambda **kwargs: GroqProvider(**kwargs))
    return registry
