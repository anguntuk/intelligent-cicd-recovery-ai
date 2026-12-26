from __future__ import annotations

import pytest

from agent_framework.providers.factory import create_provider_from_environment


def test_factory_selects_bedrock_from_github_variable_configuration(monkeypatch):
    from agent_framework.providers import bedrock_provider

    captured = {}

    class FakeBedrockProvider:
        provider_name = "bedrock"
        model = "amazon.nova-lite-v1:0"

        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(bedrock_provider, "BedrockProvider", FakeBedrockProvider, raising=False)
    provider = create_provider_from_environment({
        "LLM_PROVIDER": "bedrock",
        "LLM_MODEL": "amazon.nova-lite-v1:0",
        "LLM_REGION": "ap-south-1",
        "LLM_BASE_URL": "https://bedrock-runtime.ap-south-1.amazonaws.com",
        "LLM_TIMEOUT_SECONDS": "90",
    })

    assert provider.provider_name == "bedrock"
    assert captured == {
        "model": "amazon.nova-lite-v1:0",
        "region_name": "ap-south-1",
        "endpoint_url": "https://bedrock-runtime.ap-south-1.amazonaws.com",
        "timeout": 90.0,
    }


def test_factory_rejects_missing_bedrock_model():
    with pytest.raises(ValueError, match="LLM_MODEL"):
        create_provider_from_environment({"LLM_PROVIDER": "bedrock"})


def test_factory_rejects_unknown_provider():
    with pytest.raises(ValueError, match="Unsupported LLM_PROVIDER"):
        create_provider_from_environment({
            "LLM_PROVIDER": "unknown-provider",
            "LLM_MODEL": "some-model",
        })
