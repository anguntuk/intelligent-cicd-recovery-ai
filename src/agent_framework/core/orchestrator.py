
import json

from agent_framework.core.models import (
    AgentMessage,
    MessageRole,
)

from agent_framework.core.state import (
    AgentState,
    AgentStatus,
)

from agent_framework.providers.base import LLMProvider
from agent_framework.tools.executor import ToolExecutor


class AgentOrchestrator:

    def __init__(
        self,
        provider: LLMProvider,
        executor: ToolExecutor,
        max_iterations: int = 10,
    ):
        if max_iterations < 1:
            raise ValueError("max_iterations must be at least 1")

        self.provider = provider
        self.tool_executor = executor
        self.max_iterations = max_iterations

    def run(self, state: AgentState) -> AgentState:

        if state.status != AgentStatus.RUNNING:
            raise ValueError("Agent state is not running")

        while (
            state.status == AgentStatus.RUNNING
            and state.iteration < self.max_iterations
        ):

            # 1. Increment LLM interaction count
            state.iteration += 1

            # 2. Ask the LLM what to do next
            try:
                response = self.provider.generate_response(
                    messages=state.messages,
                    tools=self.tool_executor.get_definitions(),
                )

            except Exception as exc:
                state.stop(
                    f"LLM provider error: {type(exc).__name__}: {exc}"
                )
                break

            assistant_message = response.message

            # 3. Save the assistant response
            state.add_message(assistant_message)

            # 4. Check whether the LLM requested tools
            if assistant_message.tool_calls:

                for tool_call in assistant_message.tool_calls:

                    try:
                        # 5. Execute the requested Python tool
                        tool_result = self.tool_executor.execute(tool_call)

                        tool_content = json.dumps(
                            tool_result.to_dict(),
                            ensure_ascii=False,
                            default=str,
                        )

                    except Exception as exc:

                        # Return the error to the LLM
                        tool_content = json.dumps({
                            "error": type(exc).__name__,
                            "message": str(exc),
                        })

                    # 6. Add execution result to conversation history
                    state.add_message(
                        AgentMessage(
                            role=MessageRole.TOOL,
                            content=tool_content,
                            tool_call_id=tool_call.id,
                            name=tool_call.name,
                        )
                    )

                # Ask the LLM again using the tool results
                continue

            # 7. No tool calls: check for a final answer
            if assistant_message.content is not None:
                state.complete(assistant_message.content)
            else:
                state.stop(
                    "LLM returned neither tool calls nor final content."
                )

        # 8. Prevent unlimited LLM interactions
        if state.status == AgentStatus.RUNNING:
            state.stop(
                f"Maximum iterations reached: {self.max_iterations}"
            )

        return state
