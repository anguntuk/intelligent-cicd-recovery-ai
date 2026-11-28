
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
        max_iterations: int = 20,
        max_tool_calls: int = 8,
    ):
        if max_iterations < 1:
            raise ValueError("max_iterations must be at least 1")

        if max_tool_calls < 1:
            raise ValueError("max_tool_calls must be at least 1")

        self.provider = provider
        self.executor = executor
        self.max_iterations = max_iterations
        self.max_tool_calls = max_tool_calls

    def run(self, state: AgentState) -> AgentState:

        if state.status != AgentStatus.RUNNING:
            raise ValueError("Agent state is not running")

        tool_call_attempts = 0
        seen_tool_calls = set()

        force_final_answer = False
        final_instruction_added = False

        while (
            state.status == AgentStatus.RUNNING
            and state.iteration < self.max_iterations
        ):

            # 1. If the tool budget is exhausted, request
            #    a final answer without exposing more tools.
            if force_final_answer and not final_instruction_added:

                state.add_message(
                    AgentMessage(
                        role=MessageRole.USER,
                        content=(
                            "The investigation tool-call budget has been "
                            "reached. Do not request additional tools. "
                            "Use the evidence already collected and provide "
                            "your final investigation report. Clearly state "
                            "any remaining uncertainty."
                        ),
                    )
                )

                final_instruction_added = True

            # 2. Disable tool definitions during final-answer phase.
            available_tools = (
                []
                if force_final_answer
                else self.executor.get_definitions()
            )

            # 3. Ask the LLM what to do next.
            state.iteration += 1

            try:
                response = self.provider.generate_response(
                    messages=state.messages,
                    tools=available_tools,
                )

            except Exception as exc:
                state.stop(
                    f"LLM provider error: {type(exc).__name__}: {exc}"
                )
                break

            assistant_message = response.message

            # 4. Save assistant response.
            state.add_message(assistant_message)

            # 5. Process requested tools.
            if assistant_message.tool_calls:

                # Never execute tools during final-answer phase.
                if force_final_answer:
                    state.stop(
                        "LLM requested tools after tool access "
                        "was disabled for final response."
                    )
                    break

                for tool_call in assistant_message.tool_calls:

                    tool_call_attempts += 1

                    signature = json.dumps(
                        {
                            "name": tool_call.name,
                            "arguments": tool_call.arguments,
                        },
                        sort_keys=True,
                        separators=(",", ":"),
                        default=str,
                    )

                    # 6. Reject calls beyond the configured budget.
                    if tool_call_attempts > self.max_tool_calls:

                        result = {
                            "tool_call_id": tool_call.id,
                            "tool_name": tool_call.name,
                            "status": "rejected",
                            "output": None,
                            "error": {
                                "type": "ToolBudgetExceeded",
                                "message": "Maximum tool-call budget reached.",
                            },
                        }

                        force_final_answer = True

                    # 7. Reject identical repeated requests.
                    elif signature in seen_tool_calls:

                        result = {
                            "tool_call_id": tool_call.id,
                            "tool_name": tool_call.name,
                            "status": "rejected",
                            "output": None,
                            "error": {
                                "type": "DuplicateToolCall",
                                "message": (
                                    "This tool has already been requested "
                                    "with identical arguments."
                                ),
                            },
                        }

                    else:

                        seen_tool_calls.add(signature)

                        try:
                            tool_result = self.executor.execute(tool_call)

                            result = tool_result.to_dict()

                        except Exception as exc:

                            result = {
                                "tool_call_id": tool_call.id,
                                "tool_name": tool_call.name,
                                "status": "failed",
                                "output": None,
                                "error": {
                                    "type": type(exc).__name__,
                                    "message": str(exc),
                                },
                            }

                    # 8. Return tool result to the LLM conversation.
                    state.add_message(
                        AgentMessage(
                            role=MessageRole.TOOL,
                            content=json.dumps(
                                result,
                                ensure_ascii=False,
                                default=str,
                            ),
                            tool_call_id=tool_call.id,
                            name=tool_call.name,
                        )
                    )

                # Switch to final-answer mode when budget is consumed.
                if tool_call_attempts >= self.max_tool_calls:
                    force_final_answer = True

                continue

            # 9. Process final answer.
            content = assistant_message.content

            if isinstance(content, str) and content.strip():
                state.complete(content)
            else:
                state.stop(
                    "LLM returned neither tool calls nor final content."
                )

        # 10. Enforce maximum LLM interaction count.
        if state.status == AgentStatus.RUNNING:
            state.stop(
                f"Maximum iterations reached: {self.max_iterations}"
            )

        return state
