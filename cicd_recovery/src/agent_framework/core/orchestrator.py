"""LLM/tool orchestration without arbitrary interaction or tool-call ceilings."""

from __future__ import annotations

import copy
import json
from typing import Any

from agent_framework.core.models import AgentMessage, MessageRole
from agent_framework.core.state import AgentState, AgentStatus
from agent_framework.providers.base import LLMProvider
from agent_framework.tools.executor import ToolExecutor


class AgentOrchestrator:
    """Coordinate tool-assisted investigation until completion or a real stop condition.

    Successful results from explicitly cacheable read-only tools are reused for
    identical calls within the same AgentState/run. Repeated requests that add
    no new evidence trigger one final-answer turn rather than an arbitrary
    interaction or tool-call budget.
    """

    def __init__(self, provider: LLMProvider, executor: ToolExecutor):
        self.provider = provider
        self.executor = executor

    @staticmethod
    def _signature(tool_name: str, arguments: dict[str, Any]) -> str:
        return json.dumps(
            {"name": tool_name, "arguments": arguments},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        )

    @staticmethod
    def _result_fingerprint(result: dict[str, Any]) -> str:
        """Fingerprint result content without the per-call identifier."""
        stable_result = {
            key: value
            for key, value in result.items()
            if key not in {"tool_call_id", "cache_reused", "cached_from_tool_call_id"}
        }
        return json.dumps(
            stable_result,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        )

    @staticmethod
    def _tool_message(tool_call, result: dict[str, Any]) -> AgentMessage:
        return AgentMessage(
            role=MessageRole.TOOL,
            content=json.dumps(result, ensure_ascii=False, default=str),
            tool_call_id=tool_call.id,
            name=tool_call.name,
        )

    def run(self, state: AgentState) -> AgentState:
        if state.status != AgentStatus.RUNNING:
            raise ValueError("Agent state is not running")

        # These maps exist only for this investigation. They are not persisted
        # and are never shared with another repository or workflow run.
        successful_result_cache: dict[str, dict[str, Any]] = {}
        replayed_signatures: set[str] = set()
        last_result_fingerprints: dict[str, str] = {}

        finalization_requested = False

        while state.status == AgentStatus.RUNNING:
            available_tools = [] if finalization_requested else self.executor.get_definitions()
            state.iteration += 1

            try:
                response = self.provider.generate_response(
                    messages=state.messages,
                    tools=available_tools,
                )
            except Exception as exc:
                state.stop(f"LLM provider error: {type(exc).__name__}: {exc}")
                break

            assistant_message = response.message
            state.add_message(assistant_message)

            if assistant_message.tool_calls:
                if finalization_requested:
                    state.stop(
                        "The provider requested additional tools after the "
                        "orchestrator requested a final answer due to no progress."
                    )
                    break

                turn_added_new_evidence = False
                turn_detected_repeated_result = False

                for tool_call in assistant_message.tool_calls:
                    state.tool_calls_requested += 1
                    signature = self._signature(tool_call.name, tool_call.arguments)
                    cacheable = self.executor.is_cacheable(tool_call.name)

                    if cacheable and signature in successful_result_cache:
                        if signature in replayed_signatures:
                            # The same successful result has already been replayed
                            # once. Repeating it again cannot add evidence.
                            state.no_progress_events += 1
                            turn_detected_repeated_result = True
                            result = {
                                "tool_call_id": tool_call.id,
                                "tool_name": tool_call.name,
                                "status": "rejected",
                                "output": None,
                                "error": {
                                    "type": "NoProgressDetected",
                                    "message": (
                                        "This exact read-only request has already "
                                        "been executed and its result returned. "
                                        "Use that evidence or make a materially "
                                        "different request."
                                    ),
                                },
                            }
                            state.tool_rejections += 1
                        else:
                            cached_result = copy.deepcopy(successful_result_cache[signature])
                            cached_result["tool_call_id"] = tool_call.id
                            cached_result["cache_reused"] = True
                            cached_result["cached_from_tool_call_id"] = (
                                successful_result_cache[signature]["tool_call_id"]
                            )
                            replayed_signatures.add(signature)
                            state.tool_cache_hits += 1
                            result = cached_result
                    else:
                        try:
                            tool_result = self.executor.execute(tool_call)
                            state.tool_executions += 1
                            result = tool_result.to_dict()
                        except Exception as exc:
                            # ToolExecutor normally returns a ToolExecutionResult
                            # for tool failures. This branch protects the agent
                            # from unexpected executor-level exceptions.
                            state.tool_executions += 1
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

                        status = result.get("status")
                        if status == "failed":
                            state.tool_failures += 1
                        elif status == "rejected":
                            state.tool_rejections += 1

                        fingerprint = self._result_fingerprint(result)
                        previous_fingerprint = last_result_fingerprints.get(signature)

                        if previous_fingerprint == fingerprint:
                            # A non-cacheable or failed call returned exactly
                            # the same result again; this is no new evidence.
                            state.no_progress_events += 1
                            turn_detected_repeated_result = True
                        else:
                            turn_added_new_evidence = True

                        last_result_fingerprints[signature] = fingerprint

                        if cacheable and status == "succeeded":
                            successful_result_cache[signature] = copy.deepcopy(result)

                    state.add_message(self._tool_message(tool_call, result))

                if turn_detected_repeated_result and not turn_added_new_evidence:
                    finalization_requested = True
                    state.finalization_reason = (
                        "Repeated identical tool requests produced no new evidence."
                    )
                    state.add_message(
                        AgentMessage(
                            role=MessageRole.USER,
                            content=(
                                "The investigation has repeated previously executed "
                                "requests and produced no new evidence. Do not request "
                                "more tools. Use the evidence already in this conversation "
                                "to provide the final diagnosis, recommended next steps, "
                                "and any uncertainty."
                            ),
                        )
                    )

                continue

            content = assistant_message.content
            if isinstance(content, str) and content.strip():
                state.complete(content)
            else:
                state.stop("LLM returned neither tool calls nor final content.")

        return state
