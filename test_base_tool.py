from agent_framework.tools.base import BaseTool


class UppercaseTool(BaseTool):

    def __init__(self):
        super().__init__(
            name="uppercase",
            description="Convert a message to uppercase",
            parameters_schema={
                "type": "object",
                "properties": {
                    "message": {"type": "string"}
                },
                "required": ["message"],
                "additionalProperties": False,
            },
        )

    def execute(self, arguments):
        message = arguments.get("message")
        if not isinstance(message, str):
            raise ValueError("Argument 'message' must be a string")

        return {"result": message.upper()}


tool = UppercaseTool()

print("Tool name:", tool.name)
print("Tool description:", tool.description)
print("Tool definition:", tool.definition())

result = tool.execute({
    "message": "learning agentic ai"
})

print("Execution result:", result)

assert result == {
    "result": "LEARNING AGENTIC AI"
}

print("BaseTool test passed!")