"""LLM/tool orchestration without arbitrary investigation ceilings."""

from __future__ import annotations

import copy
import json
from typing import Any

from agent_framework.core.context_manager import ConversationContextManager
from agent_framework.core.evidence_store import EvidenceStore
from agent_framework.core.models import (
    AgentMessage,
    FinishReason,
    MessageRole,
)
from agent_framework.core.state import AgentState, AgentStatus
from agent_framework.providers.base import LLMProvider
from agent_framework.providers.errors import (
    ProviderError,
    ProviderErrorCategory,
    ProviderErrorDetails,
)
from agent_framework.token_management.budget import TokenBudgetManager
from agent_framework.tools.profiles import ToolProfileSelector
from agent_framework.tools.executor import ToolExecutor
from agent_framework.tools.executor import safe_request_summary


class AgentOrchestrator:
    """Coordinate tool-assisted investigation until completion or a real stop condition.

    The full sanitized tool results are retained in an in-memory, per-run
    EvidenceStore. Large results are represented in the model conversation by
    an evidence reference and preview, and can be fetched with get_evidence.
    """

    INLINE_RESULT_CHARS = 6000

    @staticmethod
    def _safe_request_summary(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return safe_request_summary(tool_name, arguments)

    def __init__(
        self,
        provider: LLMProvider,
        executor: ToolExecutor,
        evidence_store: EvidenceStore | None = None,
        context_manager: ConversationContextManager | None = None,
        inline_result_chars: int = INLINE_RESULT_CHARS,
        token_budget_manager: TokenBudgetManager | None = None,
        tool_profile_selector: ToolProfileSelector | None = None,
    ):
        if type(inline_result_chars) is not int or inline_result_chars < 500:
            raise ValueError("inline_result_chars must be an integer of at least 500")

        self.provider = provider
        self.executor = executor
        self.evidence_store = evidence_store or EvidenceStore()
        self.context_manager = context_manager or ConversationContextManager(
            self.evidence_store
        )
        self.inline_result_chars = inline_result_chars
        self.token_budget_manager = token_budget_manager or TokenBudgetManager.from_provider(provider)
        self.tool_profile_selector = tool_profile_selector or ToolProfileSelector()
        self._evidence_tools_enabled = False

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
        stable_result = {
            key: value
            for key, value in result.items()
            if key not in {
                "tool_call_id", "cache_reused", "cached_from_tool_call_id",
                "evidence_ref",
            }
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

    def _store_and_prepare_result(
        self,
        result: dict[str, Any],
        tool_call,
    ) -> tuple[dict[str, Any], int]:
        """Store the complete result, then prepare an LLM-sized representation."""
        prepared = copy.deepcopy(result)
        if tool_call.name in {"list_evidence", "get_evidence"}:
            return prepared, len(json.dumps(prepared, ensure_ascii=False, default=str))

        if not prepared.get("evidence_ref"):
            evidence_ref = self.evidence_store.add(
                source=tool_call.name,
                value=prepared,
            )
            prepared["evidence_ref"] = evidence_ref
        else:
            evidence_ref = prepared["evidence_ref"]

        serialized = json.dumps(
            prepared,
            ensure_ascii=False,
            default=str,
        )
        raw_characters = len(serialized)
        if len(serialized) <= self.inline_result_chars:
            return prepared, raw_characters

        output = prepared.get("output")
        output_text = json.dumps(
            output,
            ensure_ascii=False,
            indent=2,
            default=str,
        )
        preview_limit = max(1200, self.inline_result_chars // 2)
        self._evidence_tools_enabled = True
        prepared["output"] = {
            "truncated_for_model_context": True,
            "evidence_ref": evidence_ref,
            "original_output_characters": len(output_text),
            "preview": output_text[:preview_limit],
            "preview_truncated": len(output_text) > preview_limit,
            "retrieval_instruction": (
                "Use get_evidence with this evidence_id and line pagination "
                "to inspect the complete original result."
            ),
        }
        return prepared, raw_characters

    def _provider_messages(self, state: AgentState) -> list[AgentMessage]:
        if state.context_compaction_strength > 0:
            return self.context_manager.compact_messages(
                state.messages,
                strength=state.context_compaction_strength,
            )
        return list(state.messages)

    @staticmethod
    def _tool_schema_characters(tools) -> int:
        if not tools:
            return 0
        schemas = [
            {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            }
            for tool in tools
        ]
        return len(json.dumps(schemas, ensure_ascii=False, default=str))

    def _request_characters(self, messages, tools) -> int:
        return (
            self.context_manager.estimate_message_chars(messages)
            + self._tool_schema_characters(tools)
        )

    def _available_tools(self):
        definitions = self.executor.get_definitions()
        selected, profile = self.tool_profile_selector.select(
            definitions,
            evidence_tools_enabled=self._evidence_tools_enabled,
        )
        self._current_tool_profile = profile
        return selected

    @staticmethod
    def _record_provider_metrics(state: AgentState, provider: LLMProvider) -> None:
        metrics = getattr(provider, "last_call_metrics", None)
        if not isinstance(metrics, dict):
            return
        state.provider_transport_attempts += int(metrics.get("transport_attempts", 0) or 0)
        state.provider_transport_retries += int(metrics.get("retries", 0) or 0)
        state.provider_rate_limit_errors += int(metrics.get("rate_limit_errors", 0) or 0)
        state.provider_quota_exhaustions += int(metrics.get("quota_exhaustions", 0) or 0)
        state.provider_request_size_errors += int(metrics.get("request_size_errors", 0) or 0)
        state.provider_context_window_errors += int(metrics.get("context_window_errors", 0) or 0)
        state.provider_unavailable_errors += int(metrics.get("unavailable_errors", 0) or 0)
        state.provider_authentication_errors += int(metrics.get("authentication_errors", 0) or 0)
        category = metrics.get("last_error_category")
        if category:
            state.last_provider_error_category = str(category)

    def _assess_and_compact_to_budget(
        self,
        state: AgentState,
        messages: list[AgentMessage],
        tools,
        *,
        finalization: bool,
        continuation_text: str | None,
        finalization_retry_note: str | None,
    ) -> list[AgentMessage]:
        """Preflight a request when its model context window is configured.

        Compaction ends when the request fits or when another compaction makes
        no measurable reduction. There is no investigation-step/tool-call cap.
        """
        current = messages
        while True:
            snapshot = self.token_budget_manager.assess(
                current, tools, provider=self.provider
            )
            state.estimated_message_tokens = snapshot.estimated_message_tokens
            state.estimated_tool_schema_tokens = snapshot.estimated_tool_schema_tokens
            state.estimated_input_tokens = snapshot.estimated_input_tokens
            state.estimated_total_reserved_tokens = snapshot.estimated_total_reserved_tokens
            state.configured_context_window_tokens = snapshot.context_window_tokens
            state.token_estimation_method = snapshot.estimation_method
            state.tool_schema_profile = getattr(self, "_current_tool_profile", "unknown")
            if not snapshot.needs_compaction:
                return current

            next_strength = max(2, state.context_compaction_strength + 1)
            if finalization or continuation_text is not None:
                candidate = self.context_manager.finalization_messages(
                    state.messages,
                    reason=state.finalization_reason,
                    strength=next_strength,
                    retry_note=finalization_retry_note,
                    continuation_text=continuation_text,
                )
            else:
                candidate = self.context_manager.compact_messages(
                    state.messages,
                    strength=next_strength,
                )
            candidate_snapshot = self.token_budget_manager.assess(
                candidate, tools, provider=self.provider
            )
            if candidate_snapshot.estimated_input_tokens >= snapshot.estimated_input_tokens:
                raise ProviderError(
                    "The request still exceeds the configured model context window after useful context compaction.",
                    details=ProviderErrorDetails(
                        provider=getattr(self.provider, "provider_name", "unknown"),
                        category=ProviderErrorCategory.CONTEXT_WINDOW_EXCEEDED,
                        retryable=False,
                    ),
                )
            self._evidence_tools_enabled = True
            state.context_compaction_strength = next_strength
            state.context_compactions += 1
            current = candidate

    @staticmethod
    def _is_request_compaction_error(exc: Exception) -> bool:
        if isinstance(exc, ProviderError):
            if exc.category in {
                ProviderErrorCategory.REQUEST_TOO_LARGE,
                ProviderErrorCategory.CONTEXT_WINDOW_EXCEEDED,
            }:
                return True
            # A token-per-minute limit can sometimes be relieved by removing
            # redundant prompt/tool-schema content; request-per-minute limits
            # should instead be handled by the retry policy only.
            return (
                exc.category == ProviderErrorCategory.RATE_LIMIT
                and exc.limit_kind == "tpm"
            )
        return ConversationContextManager.is_context_size_error(exc)

    def _generate_with_adaptive_context(
        self,
        state: AgentState,
        tools,
        continuation_text: str | None = None,
        *,
        finalization: bool = False,
        finalization_retry_note: str | None = None,
    ):
        """Retry oversized requests by compacting context, not shrinking the answer.

        A provider request-size rejection is handled by reducing the prompt
        history first. The configured completion allowance is preserved so the
        model has enough room to reason and produce a diagnosis.
        """
        while True:
            if finalization or continuation_text is not None:
                messages = self.context_manager.finalization_messages(
                    state.messages,
                    reason=state.finalization_reason,
                    strength=max(2, state.context_compaction_strength),
                    retry_note=finalization_retry_note,
                    continuation_text=continuation_text,
                )
            else:
                messages = self._provider_messages(state)

            messages = self._assess_and_compact_to_budget(
                state,
                messages,
                tools,
                finalization=finalization,
                continuation_text=continuation_text,
                finalization_retry_note=finalization_retry_note,
            )
            state.provider_request_attempts += 1
            state.last_prompt_characters = (
                self.context_manager.estimate_message_chars(messages)
            )
            state.last_tool_schema_characters = self._tool_schema_characters(tools)
            state.last_request_characters = (
                state.last_prompt_characters + state.last_tool_schema_characters
            )
            state.tool_schema_profile = getattr(self, "_current_tool_profile", "finalization" if finalization else "unknown")
            configured_completion_budget = getattr(
                self.provider, "max_completion_tokens", None
            )
            if configured_completion_budget is not None:
                state.max_completion_tokens_per_response = int(
                    configured_completion_budget
                )

            try:
                response = self.provider.generate_response(
                    messages=messages,
                    tools=tools,
                )
                self._record_provider_metrics(state, self.provider)
                state.last_provider_error_category = None
                usage = getattr(response, "usage", None)
                if usage is not None:
                    state.input_tokens += int(getattr(usage, "input_tokens", 0) or 0)
                    state.output_tokens += int(getattr(usage, "output_tokens", 0) or 0)
                    state.total_tokens += int(getattr(usage, "total_tokens", 0) or 0)
                state.last_finish_reason = (
                    getattr(response, "raw_finish_reason", None)
                    or getattr(response.finish_reason, "value", str(response.finish_reason))
                )
                state.last_response_content_characters = len(
                    response.message.content or ""
                )
                state.last_response_reasoning_characters = int(
                    getattr(response, "reasoning_characters", 0) or 0
                )
                return response
            except Exception as exc:
                self._record_provider_metrics(state, self.provider)
                if not self._is_request_compaction_error(exc):
                    if isinstance(exc, ProviderError):
                        state.last_provider_error_category = exc.category.value
                    else:
                        state.last_provider_error_category = "provider_error"
                    raise

                # Keep TPM rate limits distinct from request-size/context-window
                # errors. A TPM limit can benefit from a smaller prompt, but it
                # is still a rate-limit event rather than an oversized request.
                is_normalized_tpm_rate_limit = (
                    isinstance(exc, ProviderError)
                    and exc.category == ProviderErrorCategory.RATE_LIMIT
                    and exc.limit_kind == "tpm"
                )
                if not is_normalized_tpm_rate_limit:
                    state.provider_size_errors += 1
                state.last_provider_error_category = (
                    exc.category.value if isinstance(exc, ProviderError)
                    else "request_size_or_tpm"
                )

                # Always initialize the parsed values. Normalized ProviderError
                # instances carry structured TPM metadata, while raw SDK errors
                # may need to be parsed by a provider adapter. Previously this
                # variable was only assigned in the raw-exception branch, then
                # referenced below for both branches; a normalized TPM error
                # therefore raised UnboundLocalError and stopped the agent.
                parsed_tpm: tuple[int, int] | None = None
                tpm_used: int | None = None
                if isinstance(exc, ProviderError):
                    state.provider_tpm_limit = exc.limit
                    state.last_requested_tokens = exc.requested
                    if (
                        exc.limit_kind == "tpm"
                        and exc.limit is not None
                        and exc.requested is not None
                    ):
                        parsed_tpm = (exc.limit, exc.requested)
                        tpm_used = exc.used
                else:
                    tpm_parser = getattr(self.provider, "parse_tpm_limit_error", None)
                    parsed_tpm = tpm_parser(exc) if callable(tpm_parser) else None
                    if parsed_tpm:
                        state.provider_tpm_limit, state.last_requested_tokens = parsed_tpm

                old_size = self._request_characters(messages, tools)
                # A 413 that is only slightly above the TPM request budget still
                # needs margin. Start at level 2 so the first retry removes both
                # old activity and excess initial context, rather than doing a
                # cosmetic level-1 compaction.
                next_strength = max(2, state.context_compaction_strength + 1)
                self._evidence_tools_enabled = True
                previous_candidate_size: int | None = None
                best_candidate = None
                best_strength = None
                best_size = old_size

                if parsed_tpm and parsed_tpm[1] > 0:
                    # For providers that report current window usage, compact
                    # against the remaining allowance, not the total window.
                    # Raw legacy provider parsers may only return (limit,
                    # requested), in which case used remains unknown.
                    available_tokens = max(
                        0,
                        parsed_tpm[0] - (tpm_used or 0),
                    )
                    target_fraction = max(
                        0.70,
                        min(
                            0.88,
                            (available_tokens / parsed_tpm[1]) * 0.90,
                        ),
                    )
                else:
                    target_fraction = 0.82

                while True:
                    if finalization or continuation_text is not None:
                        candidate = self.context_manager.finalization_messages(
                            state.messages,
                            reason=state.finalization_reason,
                            strength=next_strength,
                            retry_note=finalization_retry_note,
                            continuation_text=continuation_text,
                        )
                    else:
                        candidate = self.context_manager.compact_messages(
                            state.messages,
                            strength=next_strength,
                        )
                    candidate_size = self._request_characters(candidate, tools)

                    if candidate_size < best_size:
                        best_candidate = candidate
                        best_strength = next_strength
                        best_size = candidate_size

                    if candidate_size <= old_size * target_fraction:
                        break
                    if previous_candidate_size == candidate_size:
                        break
                    previous_candidate_size = candidate_size
                    next_strength += 1

                if best_candidate is None:
                    raise RuntimeError(
                        "The provider rejected the request size, but the conversation "
                        "could not be compacted further while preserving evidence "
                        "references. Reduce redundant tool output or review the "
                        "provider's request limit. Original error: "
                        f"{type(exc).__name__}: {exc}"
                    ) from exc

                state.context_compaction_strength = int(best_strength or next_strength)
                state.context_compactions += 1
                state.evidence_records = self.evidence_store.count
                state.last_request_characters = best_size
                state.last_prompt_characters = self.context_manager.estimate_message_chars(
                    best_candidate
                )
                # Retry immediately with a materially smaller prompt. The next
                # request is not counted as a new investigation turn.
                continue

    @staticmethod
    def _is_tool_call_blocked_error(exc: Exception) -> bool:
        text = str(exc).casefold()
        return any(
            marker in text
            for marker in (
                "tool choice is none",
                "tool call validation failed",
                "tool_use_failed",
                "model called a tool",
            )
        )

    def _recover_finalization_tool_attempt(
        self,
        state: AgentState,
        detail: str,
    ) -> bool:
        """Retry one blocked finalizer tool attempt, then emit an honest fallback.

        This is a bounded recovery for a single provider protocol error, not a
        ceiling on investigation turns or tool calls.
        """
        state.finalization_tool_call_errors += 1
        state.last_finalization_error = detail[:2000]
        state.last_provider_error_category = "tool_call_during_finalization"
        if state.finalization_retry_count < 1:
            state.finalization_retry_count += 1
            state.finalization_reason = (
                (state.finalization_reason or "Investigation finalization")
                + " A previous finalization attempt tried to call a tool."
            )
            state.context_compaction_strength = max(
                3, state.context_compaction_strength
            )
            state.context_compactions += 1
            return True

        state.finalization_fallback_used = True
        state.final_answer = self.context_manager.fallback_evidence_report(
            state.messages,
            reason=detail,
        )
        state.stop(
            "The provider repeatedly attempted a tool call during text-only "
            "finalization; returned an evidence-only fallback report."
        )
        return False

    def run(self, state: AgentState) -> AgentState:
        if state.status != AgentStatus.RUNNING:
            raise ValueError("Agent state is not running")

        successful_result_cache: dict[str, dict[str, Any]] = {}
        replayed_signatures: set[str] = set()
        last_result_fingerprints: dict[str, str] = {}
        finalization_requested = False
        continuing_final_answer = False
        final_answer_parts: list[str] = []
        last_final_part = ""

        while state.status == AgentStatus.RUNNING:
            available_tools = (
                []
                if finalization_requested or continuing_final_answer
                else self._available_tools()
            )

            state.iteration += 1
            is_finalization_turn = finalization_requested or continuing_final_answer
            try:
                response = self._generate_with_adaptive_context(
                    state,
                    available_tools,
                    continuation_text=(
                        "\n\n".join(final_answer_parts)
                        if continuing_final_answer else None
                    ),
                    finalization=is_finalization_turn,
                    finalization_retry_note=(
                        "A previous attempt tried to invoke a function. This request "
                        "is text-only: return the requested report as plain Markdown "
                        "and do not emit a function/tool call."
                        if state.finalization_retry_count else None
                    ),
                )
            except Exception as exc:
                if is_finalization_turn and self._is_tool_call_blocked_error(exc):
                    should_retry = self._recover_finalization_tool_attempt(
                        state,
                        f"{type(exc).__name__}: {exc}",
                    )
                    if should_retry:
                        continue
                    break
                state.last_provider_error_category = "provider_error"
                state.stop(f"LLM provider error: {type(exc).__name__}: {exc}")
                break

            assistant_message = response.message
            if assistant_message.tool_calls and is_finalization_turn:
                should_retry = self._recover_finalization_tool_attempt(
                    state,
                    "The model returned a tool call during a text-only finalization turn.",
                )
                if should_retry:
                    continue
                break
            state.add_message(assistant_message)

            if assistant_message.tool_calls:

                turn_added_new_evidence = False
                turn_detected_repeated_result = False

                for tool_call in assistant_message.tool_calls:
                    raw_characters = 0
                    state.tool_calls_requested += 1
                    signature = self._signature(
                        tool_call.name,
                        tool_call.arguments,
                    )
                    cacheable = self.executor.is_cacheable(tool_call.name)

                    if cacheable and signature in successful_result_cache:
                        if signature in replayed_signatures:
                            state.no_progress_events += 1
                            state.tool_no_progress_guard_events += 1
                            turn_detected_repeated_result = True
                            result = {
                                "tool_call_id": tool_call.id,
                                "tool_name": tool_call.name,
                                "status": "no_progress",
                                "output": None,
                                "request_summary": self._safe_request_summary(
                                    tool_call.name,
                                    tool_call.arguments,
                                ),
                                "error": {
                                    "type": "NoProgressDetected",
                                    "message": (
                                        "This exact read-only request and its result "
                                        "have already been returned. Use that evidence "
                                        "or make a materially different request."
                                    ),
                                    "code": "no_progress",
                                    "category": "orchestration_guard",
                                },
                            }
                        else:
                            result = copy.deepcopy(
                                successful_result_cache[signature]
                            )
                            result["tool_call_id"] = tool_call.id
                            result["cache_reused"] = True
                            result["cached_from_tool_call_id"] = (
                                successful_result_cache[signature]["tool_call_id"]
                            )
                            replayed_signatures.add(signature)
                            state.tool_cache_hits += 1
                            result, raw_characters = self._store_and_prepare_result(
                                result, tool_call
                            )
                    else:
                        try:
                            tool_result = self.executor.execute(tool_call)
                            state.tool_executions += 1
                            result = tool_result.to_dict()
                        except Exception as exc:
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
                            state.no_progress_events += 1
                            turn_detected_repeated_result = True
                        else:
                            turn_added_new_evidence = True
                        last_result_fingerprints[signature] = fingerprint

                        if status == "succeeded":
                            result, raw_characters = self._store_and_prepare_result(
                                result, tool_call
                            )
                            if cacheable:
                                successful_result_cache[signature] = copy.deepcopy(
                                    result
                                )
                        else:
                            # Keep sanitized failures available to the current model
                            # turn, but do not add failed attempts to the Knowledge Manager.
                            result, raw_characters = self._store_and_prepare_result(
                                result, tool_call
                            )

                    state.tool_result_characters += raw_characters or len(
                        json.dumps(result, ensure_ascii=False, default=str)
                    )
                    state.add_message(self._tool_message(tool_call, result))

                state.evidence_records = self.evidence_store.count
                if turn_detected_repeated_result and not turn_added_new_evidence:
                    finalization_requested = True
                    state.finalization_reason = (
                        "Repeated identical tool requests produced no new evidence."
                    )
                    if state.context_compaction_strength < 2:
                        state.context_compaction_strength = 2
                        state.context_compactions += 1
                    state.add_message(
                        AgentMessage(
                            role=MessageRole.USER,
                            content=(
                                "The investigation has repeated previously executed "
                                "requests and produced no new evidence. Do not request "
                                "more tools. Use the evidence already collected to "
                                "provide the final diagnosis, recommended next steps, "
                                "and remaining uncertainty."
                            ),
                        )
                    )
                continue

            content = assistant_message.content
            if isinstance(content, str) and content.strip():
                if continuing_final_answer:
                    if content.strip() == last_final_part.strip():
                        state.stop(
                            "Final-answer continuation repeated the previous text "
                            "without adding new content."
                        )
                        break
                    final_answer_parts.append(content)
                    last_final_part = content
                elif response.finish_reason == FinishReason.LENGTH:
                    continuing_final_answer = True
                    final_answer_parts.append(content)
                    last_final_part = content

                if response.finish_reason == FinishReason.LENGTH:
                    # The per-response generation allowance is not an overall
                    # diagnosis-length limit. Continue the final report in a
                    # subsequent request with tools disabled.
                    state.add_message(
                        AgentMessage(
                            role=MessageRole.USER,
                            content=(
                                "Continue the final investigation report from where "
                                "the previous response ended. Do not repeat the prior "
                                "text. Finish the requested sections and clearly state "
                                "any remaining uncertainty."
                            ),
                        )
                    )
                    continue

                if continuing_final_answer:
                    state.complete("\n\n".join(final_answer_parts))
                else:
                    state.complete(content)
            else:
                state.empty_response_events += 1
                if state.empty_response_retries == 0:
                    state.empty_response_retries += 1
                    finalization_requested = True
                    state.finalization_reason = (
                        "Provider returned an empty assistant message; retrying "
                        "with a compact final-answer request."
                    )
                    restore_budget = getattr(
                        self.provider, "restore_completion_budget", None
                    )
                    if callable(restore_budget):
                        restored = restore_budget()
                        state.max_completion_tokens_per_response = int(restored)

                    previous_strength = state.context_compaction_strength
                    state.context_compaction_strength = max(
                        2, state.context_compaction_strength
                    )
                    if state.context_compaction_strength > previous_strength:
                        state.context_compactions += 1

                    state.add_message(
                        AgentMessage(
                            role=MessageRole.USER,
                            content=(
                                "Your previous response contained no visible final text "
                                f"(finish_reason={state.last_finish_reason or 'unknown'}). "
                                "Do not call tools. Produce the final CI/CD failure "
                                "diagnosis now using the collected evidence. If evidence "
                                "is incomplete, state the uncertainty explicitly and give "
                                "the best-supported next investigation steps."
                            ),
                        )
                    )
                    continue

                state.stop(
                    "LLM returned no visible final content after a finalization retry "
                    f"(finish_reason={state.last_finish_reason or 'unknown'}, "
                    f"reasoning_characters={state.last_response_reasoning_characters})."
                )

        return state
