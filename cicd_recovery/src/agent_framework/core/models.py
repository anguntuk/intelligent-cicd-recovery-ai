
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class MessageRole(str, Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"

class FinishReason(str, Enum):
    STOP = "stop"
    TOOL_CALLS = "tool_calls"
    LENGTH = "length"
    CONTENT_FILTER = "content_filter"
    ERROR = "error"
    UNKNOWN = "unknown"

@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None

@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class AgentMessage:
    role: MessageRole
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None


@dataclass
class AgentResponse:
    message: AgentMessage
    finish_reason: FinishReason = FinishReason.UNKNOWN
    usage: TokenUsage = field(default_factory=TokenUsage)
    # Diagnostic metadata only; do not retain or expose model reasoning text.
    reasoning_characters: int = 0
    raw_finish_reason: str | None = None


class ToolExecutionStatus(str, Enum):
    SUCCEEDED = "succeeded"
    REJECTED = "rejected"
    FAILED = "failed"


@dataclass(frozen=True)
class ToolExecutionResult:
    tool_call_id: str
    tool_name: str
    status: ToolExecutionStatus

    output: Any = None
    request_summary: dict[str, Any] | None = None

    error_type: str | None = None
    error_message: str | None = None
    error_code: str | None = None
    error_category: str | None = None

    def to_dict(self) -> dict[str, Any]:

        error = None

        if self.error_type is not None:
            error = {
                "type": self.error_type,
                "message": self.error_message,
                "code": self.error_code,
                "category": self.error_category,
            }

        payload = {
            "tool_call_id": self.tool_call_id,
            "tool_name": self.tool_name,
            "status": self.status.value,
            "output": self.output,
            "error": error,
        }
        if self.request_summary is not None:
            payload["request_summary"] = self.request_summary
        return payload


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]
