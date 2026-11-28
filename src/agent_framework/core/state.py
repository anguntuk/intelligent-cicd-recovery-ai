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

    def add_message(self, message: AgentMessage) -> None:
        # Add the message to conversation history
        self.messages.append(message)
       
    def complete(self, answer: str) -> None:
        # Update the agent status and final answer
        self.status = AgentStatus.COMPLETED
        self.final_answer = answer

    def stop(self, reason: str) -> None:
        # Update the status and stop reason
        self.status = AgentStatus.STOPPED
        self.stop_reason = reason