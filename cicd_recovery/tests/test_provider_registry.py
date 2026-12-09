import pytest

from agent_framework.providers.base import LLMProvider
from agent_framework.providers.registry import ProviderRegistry


class DummyProvider(LLMProvider):
    def generate_response(self, messages, tools=None):
        raise NotImplementedError


def test_registry_creates_registered_provider():
    registry = ProviderRegistry()
    registry.register("dummy", lambda **kwargs: DummyProvider())
    assert isinstance(registry.create("DUMMY"), DummyProvider)
    assert registry.names() == ("dummy",)


def test_registry_rejects_duplicate_and_unknown_names():
    registry = ProviderRegistry()
    registry.register("dummy", lambda **kwargs: DummyProvider())
    with pytest.raises(ValueError, match="already registered"):
        registry.register("dummy", lambda **kwargs: DummyProvider())
    with pytest.raises(ValueError, match="not registered"):
        registry.create("unknown")
