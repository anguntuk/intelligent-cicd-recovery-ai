from agent_framework.core.models import AgentMessage, MessageRole, ToolDefinition
from agent_framework.token_management.budget import TokenBudgetManager


def test_estimates_messages_and_tool_schemas_separately():
    manager = TokenBudgetManager(
        context_window_tokens=20000,
        output_reserve_tokens=2000,
        safety_margin_tokens=200,
    )
    tools = [ToolDefinition(name="inspect", description="Read file", parameters={"type": "object"})]
    result = manager.assess(
        [AgentMessage(role=MessageRole.USER, content="Inspect the repository")],
        tools,
    )
    assert result.estimated_message_tokens > 0
    assert result.estimated_tool_schema_tokens > 0
    assert result.estimated_input_tokens == (
        result.estimated_message_tokens + result.estimated_tool_schema_tokens
    )
    assert result.output_reserve_tokens == 2000
    assert result.needs_compaction is False
    assert result.estimation_method.startswith("character_heuristic_")


def test_reports_when_context_compaction_is_needed():
    manager = TokenBudgetManager(
        context_window_tokens=1000,
        output_reserve_tokens=300,
        safety_margin_tokens=100,
        target_utilization=1.0,
    )
    result = manager.assess([
        AgentMessage(role=MessageRole.USER, content="large diagnostic text " * 500)
    ])
    assert result.needs_compaction is True
    assert result.estimated_input_capacity == 600


def test_uses_provider_tokenizer_when_available():
    class Provider:
        max_completion_tokens = 100
        def count_tokens(self, text):
            return len(text.split())

    result = TokenBudgetManager().assess(
        [AgentMessage(role=MessageRole.USER, content="one two three")],
        provider=Provider(),
    )
    assert result.estimation_method == "provider_tokenizer"
    assert result.estimated_message_tokens > 0
