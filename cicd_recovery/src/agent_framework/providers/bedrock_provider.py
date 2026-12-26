"""Amazon Bedrock Converse adapter for the provider-neutral agent contract.

The adapter intentionally does not set inferenceConfig, token caps, context
budgets, temperature, topP, or model-specific options. Bedrock/model defaults
remain authoritative. Tool calls and tool results are normalized to the
agent framework's common message types.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from agent_framework.core.models import (
    AgentMessage,
    AgentResponse,
    FinishReason,
    MessageRole,
    TokenUsage,
    ToolCall,
    ToolDefinition,
)
from agent_framework.providers.base import LLMProvider, ProviderCapabilities
from agent_framework.providers.errors import (
    ProviderError,
    ProviderErrorCategory,
    ProviderErrorDetails,
    normalize_provider_exception,
)


class BedrockProvider(LLMProvider):
    """Model-agnostic Amazon Bedrock adapter using the Converse API.

    Credentials are resolved through the standard AWS credential chain. In
    GitHub Actions, prefer short-lived credentials obtained through OIDC.
    A pre-built client can be injected for tests.
    """

    provider_name = "bedrock"

    def __init__(
        self,
        model: str,
        *,
        region_name: str | None = None,
        endpoint_url: str | None = None,
        timeout: float = 120.0,
        client: Any | None = None,
    ) -> None:
        if not isinstance(model, str) or not model.strip():
            raise ValueError("A valid Amazon Bedrock model ID or inference profile ID is required")
        if timeout <= 0:
            raise ValueError("Timeout must be positive")

        self.model = model.strip()
        self.region_name = region_name.strip() if isinstance(region_name, str) and region_name.strip() else None

        if client is not None:
            self.client = client
            return

        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:
            raise RuntimeError(
                "Boto3 is required for Amazon Bedrock. Install the bedrock optional dependency."
            ) from exc

        # The common ResilientLLMProvider owns application-level transport retry
        # policy. Keep Botocore to one attempt so retries are not multiplied or
        # hidden inside the SDK. This does not impose token or request-rate caps.
        client_config = Config(
            connect_timeout=timeout,
            read_timeout=timeout,
            retries={"mode": "standard", "total_max_attempts": 1},
        )
        session = boto3.Session()
        self.client = session.client(
            "bedrock-runtime",
            region_name=self.region_name,
            endpoint_url=endpoint_url or None,
            config=client_config,
        )

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            supports_tools=True,
            supports_json_mode=False,
            supports_streaming=False,
            context_window_tokens=None,
            exact_token_estimation=False,
        )

    @staticmethod
    def _tool_result_content(message: AgentMessage) -> dict[str, Any]:
        if not message.tool_call_id:
            raise ValueError("Tool result must contain tool_call_id")

        content_text = message.content or ""
        block: dict[str, Any] = {
            "toolResult": {
                "toolUseId": message.tool_call_id,
                "content": [{"text": content_text}],
            }
        }

        # Agent tool messages are JSON-serialized ToolExecutionResult records.
        # Preserve the original text exactly, but map failed/rejected results to
        # Bedrock's standardized tool-result error status when recognizable.
        try:
            import json
            result = json.loads(content_text)
        except (TypeError, ValueError):
            result = None
        if isinstance(result, Mapping) and result.get("status") in {"failed", "rejected"}:
            block["toolResult"]["status"] = "error"

        return block

    @classmethod
    def _messages_to_bedrock(
        cls,
        messages: Sequence[AgentMessage],
    ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        system: list[dict[str, str]] = []
        conversation: list[dict[str, Any]] = []
        index = 0

        while index < len(messages):
            message = messages[index]

            if message.role == MessageRole.SYSTEM:
                if message.content is not None:
                    system.append({"text": message.content})
                index += 1
                continue

            if message.role == MessageRole.TOOL:
                # Bedrock expects tool results in a user message. Group
                # consecutive tool results so parallel tool calls are answered
                # together in the same user message after the assistant turn.
                content_blocks: list[dict[str, Any]] = []
                while index < len(messages) and messages[index].role == MessageRole.TOOL:
                    content_blocks.append(cls._tool_result_content(messages[index]))
                    index += 1
                conversation.append({"role": "user", "content": content_blocks})
                continue

            if message.role not in {MessageRole.USER, MessageRole.ASSISTANT}:
                raise ValueError(f"Unsupported Bedrock message role: {message.role}")

            content_blocks = []
            if message.content is not None:
                content_blocks.append({"text": message.content})

            if message.role == MessageRole.ASSISTANT:
                for tool_call in message.tool_calls:
                    content_blocks.append({
                        "toolUse": {
                            "toolUseId": tool_call.id,
                            "name": tool_call.name,
                            "input": tool_call.arguments,
                        }
                    })

            if not content_blocks:
                raise ValueError(
                    f"Bedrock {message.role.value} message must contain text or tool calls"
                )

            conversation.append({"role": message.role.value, "content": content_blocks})
            index += 1

        if not conversation:
            raise ValueError("At least one user or assistant message is required for Bedrock Converse")

        return conversation, system

    @staticmethod
    def _tools_to_bedrock(tools: Sequence[ToolDefinition]) -> dict[str, Any]:
        return {
            "tools": [
                {
                    "toolSpec": {
                        "name": tool.name,
                        "description": tool.description,
                        "inputSchema": {"json": tool.parameters},
                    }
                }
                for tool in tools
            ]
        }

    @staticmethod
    def _normalize_finish_reason(reason: str | None) -> FinishReason:
        mapping = {
            "end_turn": FinishReason.STOP,
            "tool_use": FinishReason.TOOL_CALLS,
            "max_tokens": FinishReason.LENGTH,
            "stop_sequence": FinishReason.STOP,
            "guardrail_intervened": FinishReason.CONTENT_FILTER,
            "content_filtered": FinishReason.CONTENT_FILTER,
            "malformed_model_output": FinishReason.ERROR,
            "model_context_window_exceeded": FinishReason.LENGTH,
        }
        return mapping.get(reason or "", FinishReason.UNKNOWN)

    @staticmethod
    def _response_to_agent(response: Mapping[str, Any]) -> AgentResponse:
        output = response.get("output") or {}
        raw_message = output.get("message") if isinstance(output, Mapping) else None
        if not isinstance(raw_message, Mapping):
            raise ValueError("Amazon Bedrock response is missing output.message")
        if raw_message.get("role") != "assistant":
            raise ValueError("Expected an assistant message from Amazon Bedrock")

        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        blocks = raw_message.get("content") or []
        if not isinstance(blocks, list):
            raise ValueError("Amazon Bedrock message content must be a list")

        for block in blocks:
            if not isinstance(block, Mapping):
                raise ValueError("Invalid Amazon Bedrock content block")
            text_value = block.get("text")
            if isinstance(text_value, str):
                text_parts.append(text_value)

            tool_use = block.get("toolUse")
            if tool_use is not None:
                if not isinstance(tool_use, Mapping):
                    raise ValueError("Invalid Bedrock toolUse block")
                call_id = tool_use.get("toolUseId")
                name = tool_use.get("name")
                arguments = tool_use.get("input")
                if not isinstance(call_id, str) or not call_id:
                    raise ValueError("Bedrock toolUse is missing toolUseId")
                if not isinstance(name, str) or not name:
                    raise ValueError("Bedrock toolUse is missing name")
                if not isinstance(arguments, Mapping):
                    raise ValueError("Bedrock toolUse input must be a JSON object")
                tool_calls.append(ToolCall(
                    id=call_id,
                    name=name,
                    arguments=dict(arguments),
                ))

        usage_data = response.get("usage") or {}
        if not isinstance(usage_data, Mapping):
            raise ValueError("Invalid Amazon Bedrock usage information")
        input_tokens = usage_data.get("inputTokens")
        output_tokens = usage_data.get("outputTokens")
        total_tokens = usage_data.get("totalTokens")
        if total_tokens is None and input_tokens is not None and output_tokens is not None:
            total_tokens = int(input_tokens) + int(output_tokens)

        raw_reason = response.get("stopReason")
        return AgentResponse(
            message=AgentMessage(
                role=MessageRole.ASSISTANT,
                content="\n".join(text_parts) if text_parts else None,
                tool_calls=tool_calls,
            ),
            finish_reason=BedrockProvider._normalize_finish_reason(
                raw_reason if isinstance(raw_reason, str) else None
            ),
            usage=TokenUsage(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=total_tokens,
            ),
            raw_finish_reason=raw_reason if isinstance(raw_reason, str) else None,
        )

    @staticmethod
    def _retry_after(headers: Mapping[str, Any]) -> float | None:
        raw = next(
            (str(value) for key, value in headers.items() if str(key).casefold() == "retry-after"),
            None,
        )
        if not raw:
            return None
        try:
            return max(0.0, float(raw))
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(raw)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                return None

    @classmethod
    def _normalize_bedrock_exception(cls, exc: Exception) -> ProviderError:
        if isinstance(exc, ProviderError):
            return exc

        response = getattr(exc, "response", None)
        if not isinstance(response, Mapping):
            return normalize_provider_exception(exc, provider=cls.provider_name)

        error_data = response.get("Error") or {}
        metadata = response.get("ResponseMetadata") or {}
        if not isinstance(error_data, Mapping) or not isinstance(metadata, Mapping):
            return normalize_provider_exception(exc, provider=cls.provider_name)

        code = str(error_data.get("Code") or type(exc).__name__)
        message = str(error_data.get("Message") or str(exc))
        status = metadata.get("HTTPStatusCode")
        headers = metadata.get("HTTPHeaders") or {}
        if not isinstance(headers, Mapping):
            headers = {}
        retry_after = cls._retry_after(headers)
        folded = (code + " " + message).casefold()

        if code in {"ThrottlingException", "TooManyRequestsException"} or status == 429:
            category = ProviderErrorCategory.RATE_LIMIT
            retryable = True
        elif code == "ServiceQuotaExceededException":
            category = ProviderErrorCategory.QUOTA_EXHAUSTED
            retryable = False
        elif code in {"AccessDeniedException", "ForbiddenException"} or status == 403:
            category = ProviderErrorCategory.AUTHORIZATION
            retryable = False
        elif code in {"UnrecognizedClientException", "InvalidSignatureException"} or status == 401:
            category = ProviderErrorCategory.AUTHENTICATION
            retryable = False
        elif code in {"ModelTimeoutException", "RequestTimeout"} or status in {408, 504}:
            category = ProviderErrorCategory.TIMEOUT
            retryable = True
        elif code in {"ModelNotReadyException", "ServiceUnavailableException", "InternalServerException"} or status in {500, 502, 503}:
            category = ProviderErrorCategory.UNAVAILABLE
            retryable = True
        elif "context window" in folded or "too many tokens" in folded or "token limit" in folded:
            category = ProviderErrorCategory.CONTEXT_WINDOW_EXCEEDED
            retryable = False
        elif code in {"ValidationException", "ResourceNotFoundException", "ModelNotFoundException"} or status == 400:
            category = ProviderErrorCategory.INVALID_REQUEST
            retryable = False
        else:
            return normalize_provider_exception(exc, provider=cls.provider_name)

        safe_message = message[:1200]
        return ProviderError(
            safe_message,
            details=ProviderErrorDetails(
                provider=cls.provider_name,
                category=category,
                status_code=status if isinstance(status, int) else None,
                provider_code=code,
                retry_after_seconds=retry_after,
                retryable=retryable,
            ),
        )

    def generate_response(
        self,
        messages: Sequence[AgentMessage],
        tools: Sequence[ToolDefinition] | None = None,
    ) -> AgentResponse:
        conversation, system = self._messages_to_bedrock(messages)
        request: dict[str, Any] = {
            "modelId": self.model,
            "messages": conversation,
        }
        if system:
            request["system"] = system
        if tools:
            request["toolConfig"] = self._tools_to_bedrock(tools)

        # No inferenceConfig is supplied: the adapter does not truncate input,
        # cap generated output, or override model-native inference defaults.
        try:
            response = self.client.converse(**request)
        except Exception as exc:
            raise self._normalize_bedrock_exception(exc) from exc

        if not isinstance(response, Mapping):
            raise TypeError("Amazon Bedrock Converse returned an invalid response")
        return self._response_to_agent(response)
