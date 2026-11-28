from agent_framework.providers.base import LLMProvider


# Attempt 1: Create a provider without implementation
class IncompleteProvider(LLMProvider):
    pass


try:
    provider = IncompleteProvider()
except TypeError as exc:
    print("Expected error:", exc)


# Attempt 2: Create a provider with implementation
class WorkingProvider(LLMProvider):

    def generate_response(
        self,
        messages,
        tools=None,
    ):
        print("Provider method executed")


provider = WorkingProvider()

provider.generate_response(messages=[])

print("Provider contract test passed!")