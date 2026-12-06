from dataclasses import dataclass, field
from enum import Enum

from agent_framework.core.models import AgentMessage


class AgentStatus(str, Enum):
    RUNNING = "running"
    COMPLETED = "completed"
    STOPPED = "stopped"


@dataclass
class AgentState:
    messages: list[AgentMessage] = field(default_factory=list)
    iteration: int = 0
    status: AgentStatus = AgentStatus.RUNNING
    final_answer: str | None = None
    stop_reason: str | None = None
    finalization_reason: str | None = None

    # Per-investigation telemetry. These are counters, not stopping limits.
    tool_calls_requested: int = 0
    tool_executions: int = 0
    tool_cache_hits: int = 0
    tool_failures: int = 0
    tool_rejections: int = 0
    no_progress_events: int = 0

    def add_message(self, message: AgentMessage) -> None:
        self.messages.append(message)

    def complete(self, answer: str) -> None:
        self.status = AgentStatus.COMPLETED
        self.final_answer = answer

    def stop(self, reason: str) -> None:
        self.status = AgentStatus.STOPPED
        self.stop_reason = reason
