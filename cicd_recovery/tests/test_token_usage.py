from agent_framework.core.models import TokenUsage


usage = TokenUsage(
    input_tokens=500,
    output_tokens=150,
    total_tokens=650,
)

assert usage.input_tokens == 500
assert usage.output_tokens == 150
assert usage.total_tokens == 650

# Usage information may be unavailable
empty_usage = TokenUsage()

assert empty_usage.input_tokens is None

print("Token usage model test passed!")
print(usage)