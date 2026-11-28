"""Read-only tool for searching text inside repository files."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from agent_framework.safety.policy import ToolAccessLevel
from agent_framework.safety.repository_access import (
    is_sensitive_path,
    redact_sensitive_text,
)
from agent_framework.tools.base import BaseTool


SEARCH_REPOSITORY_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "description": "Text to search for in repository files",
        },
        "relative_path": {
            "type": "string",
            "description": "Optional repository directory to search within",
        },
    },
    "required": ["query"],
    "additionalProperties": False,
}


class SearchRepositoryTool(BaseTool):
    """Search bounded UTF-8 text files and return sanitized matching lines."""

    IGNORED_DIRECTORIES = {
        ".git",
        "__pycache__",
        "node_modules",
        ".venv",
        ".pytest_cache",
        ".terraform",
    }
    MAX_FILE_SIZE_BYTES = 256 * 1024
    MAX_RESULTS = 100
    MAX_MATCH_LINE_LENGTH = 1000

    def __init__(self, repo_root: str):
        resolved_root = Path(repo_root).resolve()

        if not resolved_root.exists():
            raise ValueError("Repository root does not exist")
        if not resolved_root.is_dir():
            raise ValueError("Repository root is not a directory")

        self._repo_root = resolved_root

        super().__init__(
            name="search_repository",
            description=(
                "Search text across files inside the repository; excludes "
                "generated and sensitive paths and redacts common secrets"
            ),
            parameters_schema=SEARCH_REPOSITORY_SCHEMA,
            access_level=ToolAccessLevel.READ_ONLY,
        )

    def execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Search recursively and return bounded, redacted matching lines."""

        if not isinstance(arguments, dict):
            raise TypeError("Arguments must be a dictionary")

        query_value = arguments.get("query")
        if not isinstance(query_value, str) or not query_value.strip():
            raise ValueError("A valid query string is required")
        query = query_value.strip()
        normalized_query = query.casefold()

        relative_path_value = arguments.get("relative_path", "")
        if relative_path_value is None or relative_path_value == "":
            relative_path_value = "."
        if not isinstance(relative_path_value, str):
            raise ValueError("relative_path must be a string")

        relative_path = Path(relative_path_value)
        if relative_path.is_absolute():
            raise ValueError("Absolute paths are not allowed")
        if any(part in self.IGNORED_DIRECTORIES for part in relative_path.parts):
            raise ValueError("Search directory is inside an excluded directory")

        try:
            search_dir = (self._repo_root / relative_path).resolve()
        except (OSError, RuntimeError) as exc:
            raise ValueError("Unable to resolve search directory") from exc

        if not search_dir.is_relative_to(self._repo_root):
            raise ValueError("Search directory is outside the repository root")

        selected_relative = search_dir.relative_to(self._repo_root)
        if is_sensitive_path(selected_relative):
            raise ValueError("Search directory is sensitive and cannot be accessed")

        if not search_dir.exists() or not search_dir.is_dir():
            raise ValueError("Search path does not exist or is not a directory")

        matches: list[dict[str, Any]] = []
        limit_reached = False

        def raise_walk_error(error: OSError) -> None:
            raise error

        for current_root, dirnames, filenames in os.walk(
            search_dir,
            topdown=True,
            followlinks=False,
            onerror=raise_walk_error,
        ):
            current_directory = Path(current_root)

            # Prune excluded, sensitive, or symlinked directories before descent.
            filtered_directories: list[str] = []
            for directory_name in dirnames:
                directory_path = current_directory / directory_name
                if directory_name in self.IGNORED_DIRECTORIES:
                    continue
                if directory_path.is_symlink():
                    continue
                try:
                    resolved_directory = directory_path.resolve()
                    if not resolved_directory.is_relative_to(self._repo_root):
                        continue
                    relative_directory = resolved_directory.relative_to(self._repo_root)
                except (OSError, RuntimeError, ValueError):
                    continue
                if is_sensitive_path(relative_directory):
                    continue
                filtered_directories.append(directory_name)

            dirnames[:] = sorted(filtered_directories)

            for filename in sorted(filenames):
                file_path = current_directory / filename

                if file_path.is_symlink() or not file_path.is_file():
                    continue

                try:
                    resolved_file = file_path.resolve()
                    if not resolved_file.is_relative_to(self._repo_root):
                        continue
                    relative_file = resolved_file.relative_to(self._repo_root)
                except (OSError, RuntimeError, ValueError):
                    continue

                if is_sensitive_path(relative_file):
                    continue

                try:
                    file_size = resolved_file.stat().st_size
                    if file_size > self.MAX_FILE_SIZE_BYTES:
                        continue

                    with resolved_file.open("r", encoding="utf-8") as stream:
                        for line_number, raw_line in enumerate(stream, start=1):
                            # Match against original content, but only return
                            # the best-effort-redacted representation.
                            if normalized_query not in raw_line.casefold():
                                continue

                            if len(matches) >= self.MAX_RESULTS:
                                limit_reached = True
                                break

                            safe_line = redact_sensitive_text(raw_line.rstrip("\r\n"))
                            truncated = len(safe_line) > self.MAX_MATCH_LINE_LENGTH
                            if truncated:
                                safe_line = safe_line[: self.MAX_MATCH_LINE_LENGTH]

                            matches.append(
                                {
                                    "file_path": relative_file.as_posix(),
                                    "line_number": line_number,
                                    "line": safe_line,
                                    "line_truncated": truncated,
                                }
                            )

                except (UnicodeDecodeError, OSError):
                    # Binary or unreadable files are not suitable text-search inputs.
                    continue

                if limit_reached:
                    break

            if limit_reached:
                break

        return {
            # Avoid echoing a query that itself looks like a common credential.
            "query": redact_sensitive_text(query),
            "matches": matches,
            "total_matches": len(matches),
            "limit_reached": limit_reached,
        }
