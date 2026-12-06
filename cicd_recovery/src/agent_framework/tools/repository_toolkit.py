from pathlib import Path

from agent_framework.tools.registry import ToolRegistry
from agent_framework.tools.inspect_file import InspectFileTool
from agent_framework.tools.list_repository_files import ListRepositoryFilesTool
from agent_framework.tools.search_repository import SearchRepositoryTool


def register_repository_tools(
    registry: ToolRegistry,
    repo_root: str | Path,
) -> None:
    """
    Register all read-only repository investigation tools.
    """

    resolved_root = Path(repo_root).resolve()

    if not resolved_root.exists():
        raise ValueError("Repository root does not exist")

    if not resolved_root.is_dir():
        raise ValueError("Repository root is not a directory")

    # Create repository investigation tools
    tools = [
        InspectFileTool(str(resolved_root)),
        ListRepositoryFilesTool(str(resolved_root)),
        SearchRepositoryTool(str(resolved_root)),
    ]

    # Register each tool
    for tool in tools:
        registry.register(tool)