
import json

from agent_framework.core.models import (
    AgentMessage,
    MessageRole,
    ToolCall,
    ToolDefinition,
)

from agent_framework.providers.groq_mapping import (
    message_to_groq,
    tool_to_groq,
)


# TEST 1: Normal user message

user_message = AgentMessage(
    role=MessageRole.USER,
    content="Investigate frontend build failure",
)

user_result = message_to_groq(user_message)

assert user_result == {
    "role": "user",
    "content": "Investigate frontend build failure",
}


# TEST 2: Assistant tool call

assistant_message = AgentMessage(
    role=MessageRole.ASSISTANT,
    tool_calls=[
        ToolCall(
            id="call_001",
            name="inspect_file",
            arguments={
                "file_path": "frontend/scripts/build.js"
            },
        )
    ],
)

assistant_result = message_to_groq(assistant_message)

parsed_arguments = json.loads(
    assistant_result["tool_calls"][0]["function"]["arguments"]
)

assert parsed_arguments == {
    "file_path": "frontend/scripts/build.js"
}


# TEST 3: Tool result

tool_message = AgentMessage(
    role=MessageRole.TOOL,
    content='{"file_found": true}',
    tool_call_id="call_001",
    name="inspect_file",
)

tool_result = message_to_groq(tool_message)

assert tool_result["role"] == "tool"
assert tool_result["tool_call_id"] == "call_001"
assert tool_result["name"] == "inspect_file"


# TEST 4: Tool definition

definition = ToolDefinition(
    name="inspect_file",
    description="Read a repository file",
    parameters={
        "type": "object",
        "properties": {
            "file_path": {"type": "string"}
        },
        "required": ["file_path"],
        "additionalProperties": False,
    },
)

groq_tool = tool_to_groq(definition)

assert groq_tool["type"] == "function"
assert groq_tool["function"]["name"] == "inspect_file"


print("Groq message mapping tests passed!")
print("User message:", user_result)
print("Assistant tool call:", assistant_result)
print("Tool response:", tool_result)
print("Tool definition:", groq_tool)
