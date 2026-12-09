from agent_framework.core.models import AgentMessage, MessageRole, ToolDefinition
from agent_framework.observability.token_usage import TokenEstimator


def test_estimator_reports_message_and_tool_sizes_without_enforcing_limits():
    tools = [ToolDefinition(name="inspect", description="Read file", parameters={"type": "object"})]
    message_tokens, tool_tokens, method = TokenEstimator().estimate(
        [AgentMessage(role=MessageRole.USER, content="Inspect the repository")],
        tools,
    )
    assert message_tokens > 0
    assert tool_tokens > 0
    assert method.startswith("character_heuristic_")


def test_provider_tokenizer_is_used_for_observability_when_available():
    class Provider:
        def count_tokens(self, text):
            return len(text.split())

    message_tokens, tool_tokens, method = TokenEstimator().estimate(
        [AgentMessage(role=MessageRole.USER, content="one two three")],
        provider=Provider(),
    )
    assert method == "provider_tokenizer"
    assert message_tokens > 0
    assert tool_tokens >= 0
