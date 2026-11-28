
from agent_framework.core.models import (
    AgentMessage,
    MessageRole,
)
from agent_framework.core.state import (
    AgentState,
    AgentStatus,
)

state = AgentState()

state.add_message(
    AgentMessage(
        role=MessageRole.USER,
        content="Investigate frontend build failure"
    )
)

state.iteration = 1

state.complete("Missing configuration file identified.")

assert state.status == AgentStatus.COMPLETED
assert len(state.messages) == 1
assert state.final_answer is not None

print("Agent State test passed!")
print("Status:", state.status.value)
print("Messages:", len(state.messages))
print("Answer:", state.final_answer)