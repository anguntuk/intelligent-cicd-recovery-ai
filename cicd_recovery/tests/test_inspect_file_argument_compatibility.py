from __future__ import annotations

from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_framework.tools.inspect_file import (
    INSPECT_FILE_SCHEMA,
    InspectFileTool,
)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repository"
    root.mkdir()
    (root / "frontend").mkdir()
    (root / "frontend" / "build.js").write_text(
        "console.log('build');\n",
        encoding="utf-8",
    )
    return root


def test_inspect_file_accepts_canonical_file_path_argument(repository: Path) -> None:
    tool = InspectFileTool(str(repository))

    result = tool.execute({"file_path": "frontend/build.js"})

    assert result["file_path"] == "frontend/build.js"
    assert "console.log('build')" in result["contents"]


def test_inspect_file_accepts_path_compatibility_alias(repository: Path) -> None:
    tool = InspectFileTool(str(repository))

    # Some model responses use `path`, matching the path naming used by
    # repository-listing tools. The compatibility alias must be accepted.
    result = tool.execute({"path": "frontend/build.js"})

    assert result["file_path"] == "frontend/build.js"
    assert "console.log('build')" in result["contents"]


def test_inspect_file_rejects_conflicting_path_arguments(repository: Path) -> None:
    tool = InspectFileTool(str(repository))

    with pytest.raises(ValueError, match="conflicting values"):
        tool.execute(
            {
                "file_path": "frontend/build.js",
                "path": "another-file.js",
            }
        )


def test_inspect_file_requires_one_path_argument_at_execution(
    repository: Path,
) -> None:
    tool = InspectFileTool(str(repository))

    with pytest.raises(ValueError, match="file_path string is required"):
        tool.execute({})


def test_provider_schema_accepts_both_argument_names() -> None:
    validator = Draft202012Validator(INSPECT_FILE_SCHEMA)

    validator.validate({"file_path": "frontend/build.js"})
    validator.validate({"path": "frontend/build.js"})

    with pytest.raises(Exception):
        validator.validate(
            {
                "path": "frontend/build.js",
                "unexpected": "not-allowed",
            }
        )


def test_provider_schema_rejects_conflicting_arguments_at_tool_execution(
    repository: Path,
) -> None:
    tool = InspectFileTool(str(repository))
    validator = Draft202012Validator(tool.parameters_schema)
    arguments = {
        "file_path": "frontend/build.js",
        "path": "another-file.js",
    }

    # Both names are schema-valid for Groq's pre-execution validation.
    # The tool itself enforces that the two values cannot conflict.
    validator.validate(arguments)
    with pytest.raises(ValueError, match="conflicting values"):
        tool.execute(arguments)
