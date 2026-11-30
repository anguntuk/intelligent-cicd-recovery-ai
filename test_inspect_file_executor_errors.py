from pathlib import Path

from agent_framework.core.models import ToolCall
from agent_framework.safety.policy import SafetyPolicy
from agent_framework.tools.executor import ToolExecutor
from agent_framework.tools.inspect_file import InspectFileTool
from agent_framework.tools.registry import ToolRegistry


def make_executor(repo_root: Path) -> tuple[ToolExecutor, InspectFileTool]:
    tool = InspectFileTool(str(repo_root))
    registry = ToolRegistry()
    registry.register(tool)
    return ToolExecutor(registry=registry, policy=SafetyPolicy()), tool


def test_executor_returns_actionable_inspect_file_error(tmp_path: Path) -> None:
    executor, _ = make_executor(tmp_path)
    result = executor.execute(ToolCall(
        id="call-missing",
        name="inspect_file",
        arguments={"file_path": "src/not-present.py"},
    ))
    payload = result.to_dict()
    assert payload["status"] == "failed"
    assert payload["error"]["type"] == "ValueError"
    assert payload["error"]["message"] == "Requested path is not a file: src/not-present.py"


def test_executor_redacts_secret_from_inspect_file_error(tmp_path: Path, monkeypatch) -> None:
    executor, tool = make_executor(tmp_path)

    def raise_secret_error(arguments):
        raise ValueError("api_key=super-secret-value")

    monkeypatch.setattr(tool, "execute", raise_secret_error)
    result = executor.execute(ToolCall(
        id="call-secret",
        name="inspect_file",
        arguments={"file_path": "src/app.py"},
    ))
    message = result.to_dict()["error"]["message"]
    assert "super-secret-value" not in message
    assert "[REDACTED]" in message
