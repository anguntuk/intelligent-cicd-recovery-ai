"""Environment-driven provider construction for the investigation agent."""

from __future__ import annotations

import os
from typing import Mapping

from agent_framework.providers.base import LLMProvider


def create_provider_from_environment(environ: Mapping[str, str] | None = None) -> LLMProvider:
    """Create the configured provider without coupling the agent to a vendor.

    Primary configuration uses LLM_PROVIDER and LLM_MODEL. Legacy Groq
    variables remain as a transition path for existing repositories.
    """
    env = os.environ if environ is None else environ
    provider_name = (env.get("LLM_PROVIDER") or "groq").strip().casefold()
    model = (env.get("LLM_MODEL") or "").strip()

    if not model and provider_name == "groq":
        model = (env.get("GROQ_MODEL") or "").strip()
    if not model:
        raise ValueError("Set LLM_MODEL to the configured model ID")

    timeout = float(env.get("LLM_TIMEOUT_SECONDS", "120"))
    if timeout <= 0:
        raise ValueError("LLM_TIMEOUT_SECONDS must be positive")

    if provider_name == "bedrock":
        from agent_framework.providers.bedrock_provider import BedrockProvider

        region = (
            env.get("LLM_REGION")
            or env.get("AWS_REGION")
            or env.get("AWS_DEFAULT_REGION")
            or None
        )
        return BedrockProvider(
            model=model,
            region_name=region,
            endpoint_url=(env.get("LLM_BASE_URL") or None),
            timeout=timeout,
        )

    if provider_name == "groq":
        from agent_framework.providers.groq_provider import GroqProvider

        api_key = (env.get("LLM_API_KEY") or env.get("GROQ_API_KEY") or "").strip()
        if not api_key:
            raise ValueError("Set LLM_API_KEY (or legacy GROQ_API_KEY) for the Groq provider")
        return GroqProvider(model=model, api_key=api_key, timeout=timeout)

    raise ValueError(
        f"Unsupported LLM_PROVIDER '{provider_name}'. Supported providers: groq, bedrock"
    )
