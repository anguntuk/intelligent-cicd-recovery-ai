"""Read-only tool for inspecting a text file inside a repository."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent_framework.safety.policy import ToolAccessLevel
from agent_framework.safety.repository_access import (
    is_sensitive_path,
    redact_sensitive_text,
)
from agent_framework.tools.base import BaseTool


INSPECT_FILE_SCHEMA = {
    "type": "object",
    "properties": {
        "file_path": {
            "type": "string",
            "description": "Relative path of the repository file to inspect",
        }
    },
    "required": ["file_path"],
    "additionalProperties": False,
}


class InspectFileTool(BaseTool):
    """Read one bounded, non-sensitive UTF-8 text file from a repository."""

    MAX_FILE_SIZE_BYTES = 100 * 1024

    def __init__(self, repo_root: str):
        resolved_root = Path(repo_root).resolve()

        if not resolved_root.exists():
            raise ValueError("Repository root does not exist")
        if not resolved_root.is_dir():
            raise ValueError("Repository root is not a directory")

        self._repo_root = resolved_root

        super().__init__(
            name="inspect_file",
            description=(
                "Inspect a bounded UTF-8 text file inside the repository; "
                "sensitive paths are blocked and common secrets are redacted"
            ),
            parameters_schema=INSPECT_FILE_SCHEMA,
            access_level=ToolAccessLevel.READ_ONLY,
        )

    def execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Return sanitized text content for one repository-relative file."""

        if not isinstance(arguments, dict):
            raise TypeError("Arguments must be a dictionary")

        file_path_value = arguments.get("file_path")
        if not isinstance(file_path_value, str) or not file_path_value.strip():
            raise ValueError("A valid file_path string is required")

        relative_path = Path(file_path_value)
        if relative_path.is_absolute():
            raise ValueError("Absolute paths are not allowed")

        try:
            requested_path = (self._repo_root / relative_path).resolve()
        except (OSError, RuntimeError) as exc:
            raise ValueError("Unable to resolve requested file path") from exc

        if not requested_path.is_relative_to(self._repo_root):
            raise ValueError("Requested path is outside the repository root")

        safe_relative_path = requested_path.relative_to(self._repo_root)
        if is_sensitive_path(safe_relative_path):
            raise ValueError("Access to sensitive repository files is prohibited")

        if not requested_path.is_file():
            raise ValueError("Requested path is not a file")

        try:
            file_size = requested_path.stat().st_size
        except OSError as exc:
            raise ValueError("Unable to inspect requested file") from exc

        if file_size > self.MAX_FILE_SIZE_BYTES:
            raise ValueError("File exceeds the maximum allowed size")

        try:
            contents = requested_path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("File is not valid UTF-8 text") from exc
        except OSError as exc:
            raise ValueError("Unable to read requested file") from exc

        return {
            "file_path": safe_relative_path.as_posix(),
            "contents": redact_sensitive_text(contents),
            "size_bytes": file_size,
        }
