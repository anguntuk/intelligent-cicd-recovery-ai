from pathlib import Path

import pytest

from agent_framework.tools.registry import ToolRegistry
from agent_framework.tools.repository_toolkit import (
    register_repository_tools,
)


def test_registers_all_repository_tools(tmp_path: Path):

    registry = ToolRegistry()

    register_repository_tools(registry, tmp_path)

    definitions = registry.get_definitions()

    registered_names = {
        definition.name for definition in definitions
    }

    expected_names = {
        "inspect_file",
        "list_repository_files",
        "search_repository",
    }

    assert registered_names == expected_names


def test_rejects_nonexistent_repository(tmp_path: Path):

    registry = ToolRegistry()

    invalid_root = tmp_path / "missing"

    with pytest.raises(ValueError, match="does not exist"):
        register_repository_tools(registry, invalid_root)


def test_rejects_file_as_repository_root(tmp_path: Path):

    registry = ToolRegistry()

    file_path = tmp_path / "sample.txt"
    file_path.write_text("test", encoding="utf-8")

    with pytest.raises(ValueError, match="not a directory"):
        register_repository_tools(registry, file_path)