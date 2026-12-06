"""Read-only, paginated inspection of repository text files."""

from __future__ import annotations

from itertools import islice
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
            "description": (
                "Preferred argument: path to a file inside the repository. Use the exact "
                "repository-relative path returned by list_repository_files. Absolute paths "
                "are accepted only when they resolve inside the configured repository root."
            ),
        },
        "path": {
            "type": "string",
            "description": (
                "Compatibility alias for file_path. Supply either file_path or path, not "
                "both. This alias is accepted because repository listing results commonly "
                "refer to file locations using the key path."
            ),
        },
        "start_line": {
            "type": "integer",
            "minimum": 1,
            "description": "1-based first line to return; defaults to 1.",
        },
        "max_lines": {
            "type": "integer",
            "minimum": 1,
            "description": (
                "Number of lines to return in this page; defaults to 250. "
                "Use next_start_line to fetch subsequent pages."
            ),
        },
    },
    # Groq-compatible tool-call validation cannot reliably express the union
    # requirement (file_path OR path) across all OpenAI-compatible model tiers.
    # Enforce that requirement in execute(), while accepting either key at the API.
    "required": [],
    "additionalProperties": False,
}


class InspectFileTool(BaseTool):
    """Read a page of a non-sensitive UTF-8 text file inside the repository."""

    DEFAULT_LINES_PER_READ = 250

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
                "Read a page of a repository text file. Pass the file_path argument; "
                "the path argument is also accepted as a compatibility alias. Use the "
                "exact path returned by list_repository_files. Absolute paths are accepted "
                "only when they resolve inside the repository root. Large files are read incrementally "
                "using start_line and max_lines. Sensitive paths are blocked and common secrets "
                "in returned "
                "text are redacted."
            ),
            parameters_schema=INSPECT_FILE_SCHEMA,
            access_level=ToolAccessLevel.READ_ONLY,
            cacheable=True,
        )

    def execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Return sanitized text plus pagination metadata for one file page."""

        if not isinstance(arguments, dict):
            raise TypeError("Arguments must be a dictionary")

        file_path_value = arguments.get("file_path")
        path_alias_value = arguments.get("path")

        if file_path_value is not None and path_alias_value is not None:
            if file_path_value != path_alias_value:
                raise ValueError(
                    "Supply only one of file_path or path; conflicting values were provided"
                )

        if file_path_value is None:
            file_path_value = path_alias_value

        if not isinstance(file_path_value, str) or not file_path_value.strip():
            raise ValueError(
                "A valid repository file_path string is required; the path alias is also accepted"
            )

        start_line = arguments.get("start_line", 1)
        if type(start_line) is not int or start_line < 1:
            raise ValueError("start_line must be a positive integer")

        max_lines = arguments.get("max_lines", self.DEFAULT_LINES_PER_READ)
        if type(max_lines) is not int or max_lines < 1:
            raise ValueError("max_lines must be a positive integer")

        supplied_path = Path(file_path_value)

        # Accept absolute paths only when they resolve inside this repository.
        # Relative paths remain anchored to the configured repository root.
        try:
            if supplied_path.is_absolute():
                requested_path = supplied_path.resolve()
            else:
                requested_path = (self._repo_root / supplied_path).resolve()
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError("Unable to resolve requested repository path") from exc

        if not requested_path.is_relative_to(self._repo_root):
            raise ValueError("Requested path is outside the repository root")

        safe_relative_path = requested_path.relative_to(self._repo_root)
        if is_sensitive_path(safe_relative_path):
            raise ValueError("Access to sensitive repository files is prohibited")

        if not requested_path.is_file():
            # One predictable error contract for missing paths and directories.
            raise ValueError(
                f"Requested path is not a file: {safe_relative_path.as_posix()}"
            )

        try:
            file_size = requested_path.stat().st_size
        except OSError as exc:
            raise ValueError("Unable to inspect requested repository file") from exc

        try:
            # Skip to the requested line and read one extra line to determine
            # whether another page exists. There is no total file-size limit.
            with requested_path.open("r", encoding="utf-8", newline="") as stream:
                for _ in islice(stream, start_line - 1):
                    pass
                page_with_lookahead = list(islice(stream, max_lines + 1))
        except UnicodeDecodeError as exc:
            raise ValueError("File is not valid UTF-8 text") from exc
        except OSError as exc:
            raise ValueError("Unable to read requested repository file") from exc

        has_more = len(page_with_lookahead) > max_lines
        selected_lines = page_with_lookahead[:max_lines]
        contents = "".join(selected_lines)
        end_line = start_line + len(selected_lines) - 1 if selected_lines else None
        next_start_line = end_line + 1 if has_more and end_line is not None else None

        return {
            "file_path": safe_relative_path.as_posix(),
            "contents": redact_sensitive_text(contents),
            "size_bytes": file_size,
            "start_line": start_line,
            "end_line": end_line,
            "has_more": has_more,
            "next_start_line": next_start_line,
        }
