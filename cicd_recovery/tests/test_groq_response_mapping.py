
import pytest

from agent_framework.core.models import (
    FinishReason,
    MessageRole,
)

from agent_framework.providers.groq_mapping import (
    response_from_groq,
)


# TEST 1: Groq returns a tool call

tool_response = {
    "choices": [
        {
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_001",
                        "type": "function",
                        "function": {
                            "name": "inspect_file",
                            "arguments": (
                                '{"file_path": '
                                '"frontend/scripts/build.js"}'
                            ),
                        },
                    }
                ],
            },
            "finish_reason": "tool_calls",
        }
    ],
    "usage": {
        "prompt_tokens": 500,
        "completion_tokens": 100,
        "total_tokens": 600,
    },
}


result = response_from_groq(tool_response)

assert result.message.role == MessageRole.ASSISTANT
assert result.finish_reason == FinishReason.TOOL_CALLS

tool_call = result.message.tool_calls[0]

assert tool_call.id == "call_001"
assert tool_call.name == "inspect_file"
assert tool_call.arguments == {
    "file_path": "frontend/scripts/build.js"
}

assert result.usage.input_tokens == 500
assert result.usage.output_tokens == 100
assert result.usage.total_tokens == 600

print("Groq tool response mapping passed!")


# TEST 2: Groq returns a final answer

final_response = {
    "choices": [
        {
            "message": {
                "role": "assistant",
                "content": "The configuration file is missing.",
                "tool_calls": None,
            },
            "finish_reason": "stop",
        }
    ],
    "usage": {
        "prompt_tokens": 300,
        "completion_tokens": 50,
        "total_tokens": 350,
    },
}

result = response_from_groq(final_response)

assert result.message.content == (
    "The configuration file is missing."
)

assert result.finish_reason == FinishReason.STOP
assert result.message.tool_calls == []

print("Groq final response mapping passed!")


# TEST 3: Unknown finish reason

unknown_response = {
    "choices": [
        {
            "message": {
                "role": "assistant",
                "content": "Response",
            },
            "finish_reason": "unexpected_value",
        }
    ]
}

result = response_from_groq(unknown_response)

assert result.finish_reason == FinishReason.UNKNOWN

print("Unknown finish reason handling passed!")


# TEST 4: Malformed tool arguments

malformed_response = {
    "choices": [
        {
            "message": {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "call_002",
                        "function": {
                            "name": "inspect_file",
                            "arguments": "{invalid json}",
                        },
                    }
                ],
            },
            "finish_reason": "tool_calls",
        }
    ]
}

try:
    response_from_groq(malformed_response)
    raise AssertionError("Malformed arguments were accepted")

except ValueError:
    print("Malformed tool arguments rejected!")


# TEST 5: Empty choices

try:
    response_from_groq({"choices": []})
    raise AssertionError("Empty response was accepted")

except ValueError:
    print("Empty response validation passed!")


print("All Groq response mapping tests passed!")


def test_response_mapping_records_reasoning_length_without_storing_reasoning_text():
    payload = {
        "choices": [{
            "message": {
                "role": "assistant",
                "content": "Final response.",
                "reasoning": "private reasoning text",
                "tool_calls": None,
            },
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }

    response = response_from_groq(payload)

    assert response.message.content == "Final response."
    assert response.reasoning_characters == len("private reasoning text")
    assert response.raw_finish_reason == "stop"
    assert not hasattr(response, "reasoning")
