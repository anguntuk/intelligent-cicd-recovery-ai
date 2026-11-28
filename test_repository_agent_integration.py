import json

from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    FinishReason,
    MessageRole,
    ToolCall,
)
from agent_framework.core.state import AgentState, AgentStatus
from agent_framework.core.orchestrator import AgentOrchestrator

from agent_framework.providers.mock import MockLLMProvider

from agent_framework.tools.registry import ToolRegistry
from agent_framework.tools.executor import ToolExecutor
from agent_framework.tools.repository_toolkit import (
    register_repository_tools,
)
from agent_framework.safety.policy import SafetyPolicy


def create_tool_response(call_id, name, arguments):
    """Create a simulated LLM tool-call response."""

    return AgentResponse(
        message=AgentMessage(
            role=MessageRole.ASSISTANT,
            tool_calls=[
                ToolCall(
                    id=call_id,
                    name=name,
                    arguments=arguments,
                )
            ],
        ),
        finish_reason=FinishReason.TOOL_CALLS,
    )


def test_repository_agent_investigation(tmp_path):

    # STEP 1: Prepare a sample repository
    frontend = tmp_path / "frontend"
    scripts = frontend / "scripts"

    scripts.mkdir(parents=True)

    build_file = scripts / "build.js"

    build_file.write_text(
        'const configPath = "runtime-config.json";\n'
        'console.log(configPath);\n',
        encoding="utf-8",
    )

    # STEP 2: Register repository tools
    registry = ToolRegistry()

    register_repository_tools(
        registry=registry,
        repo_root=tmp_path,
    )

    # STEP 3: Create safety policy
    policy = SafetyPolicy()

    # STEP 4: Create ToolExecutor
    executor = ToolExecutor(
        registry=registry,
        policy=policy,
    )

    # STEP 5: Simulate LLM decisions
    mock_provider = MockLLMProvider(
        responses=[
            create_tool_response(
                "call_001",
                "list_repository_files",
                {},
            ),

            create_tool_response(
                "call_002",
                "search_repository",
                {"query": "runtime-config.json"},
            ),

            create_tool_response(
                "call_003",
                "inspect_file",
                {"file_path": "frontend/scripts/build.js"},
            ),

            AgentResponse(
                message=AgentMessage(
                    role=MessageRole.ASSISTANT,
                    content=(
                        "The build script references runtime-config.json. "
                        "The repository investigation should now check "
                        "how this configuration file is generated."
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ]
    )

    # STEP 6: Create orchestrator
    orchestrator = AgentOrchestrator(
        provider=mock_provider,
        executor=executor,
    )

    # STEP 7: Create initial agent state
    state = AgentState(
        messages=[
            AgentMessage(
                role=MessageRole.USER,
                content=(
                    "Investigate the frontend build failure "
                    "caused by missing runtime-config.json."
                ),
            )
        ]
    )

    # STEP 8: Run agent
    orchestrator.run(state)

    # STEP 9: Verify agent completion
    assert state.status == AgentStatus.COMPLETED

    assert state.iteration == 4

    assert "runtime-config.json" in state.final_answer

    # STEP 10: Verify all three tools executed successfully
    tool_messages = [
        message
        for message in state.messages
        if message.role == MessageRole.TOOL
    ]

    assert len(tool_messages) == 3

    tool_results = [
        json.loads(message.content)
        for message in tool_messages
    ]

    assert all(
        result["status"] == "succeeded"
        for result in tool_results
    )

    executed_tools = [
        result["tool_name"]
        for result in tool_results
    ]

    assert executed_tools == [
        "list_repository_files",
        "search_repository",
        "inspect_file",
    ]

    print("Repository agent integration test passed!")
    print("LLM interactions:", state.iteration)
    print("Tools executed:", len(tool_results))
    print("Final answer:", state.final_answer)