"""Read-only, paginated search across UTF-8 text files in a repository."""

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
        "offset": {
            "type": "integer",
            "minimum": 0,
            "description": "Zero-based offset into matching lines. Use next_offset from the prior page.",
        },
        "page_size": {
            "type": "integer",
            "minimum": 1,
            "description": "Number of matching lines to return in this response. This is a page size, not a total-result cap; continue while has_more is true.",
        },
    },
    "required": ["query"],
    "additionalProperties": False,
}


class SearchRepositoryTool(BaseTool):
    """Search repository text line-by-line without a file-size or total-match cap."""

    IGNORED_DIRECTORIES = {
        ".git",
        "__pycache__",
        "node_modules",
        ".venv",
        ".pytest_cache",
        ".terraform",
    }
    DEFAULT_PAGE_SIZE = 100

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
                "Search text across UTF-8 repository files line-by-line. "
                "Search results are paginated, with no total-match or file-size "
                "cap. Use next_offset until has_more is false. Generated and "
                "sensitive paths are excluded and common secrets are redacted."
            ),
            parameters_schema=SEARCH_REPOSITORY_SCHEMA,
            access_level=ToolAccessLevel.READ_ONLY,
            cacheable=True,
        )

    def execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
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

        offset = arguments.get("offset", 0)
        if type(offset) is not int or offset < 0:
            raise ValueError("offset must be a non-negative integer")

        page_size = arguments.get("page_size", self.DEFAULT_PAGE_SIZE)
        if type(page_size) is not int or page_size < 1:
            raise ValueError("page_size must be a positive integer")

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
        matches_skipped = 0
        files_scanned = 0
        has_more = False
        stop_search = False

        def raise_walk_error(error: OSError) -> None:
            raise error

        for current_root, dirnames, filenames in os.walk(
            search_dir,
            topdown=True,
            followlinks=False,
            onerror=raise_walk_error,
        ):
            current_directory = Path(current_root)

            filtered_directories: list[str] = []
            for directory_name in dirnames:
                if directory_name in self.IGNORED_DIRECTORIES:
                    continue
                directory_path = current_directory / directory_name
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

                files_scanned += 1
                try:
                    # Stream lines; do not skip files based on their total size.
                    with resolved_file.open("r", encoding="utf-8") as stream:
                        for line_number, raw_line in enumerate(stream, start=1):
                            if normalized_query not in raw_line.casefold():
                                continue

                            if matches_skipped < offset:
                                matches_skipped += 1
                                continue

                            if len(matches) >= page_size:
                                has_more = True
                                stop_search = True
                                break

                            safe_line = redact_sensitive_text(raw_line.rstrip("\r\n"))
                            matches.append(
                                {
                                    "file_path": relative_file.as_posix(),
                                    "line_number": line_number,
                                    "line": safe_line,
                                    "line_truncated": False,
                                }
                            )
                except (UnicodeDecodeError, OSError):
                    # Binary or unreadable files are unsuitable search inputs.
                    continue

                if stop_search:
                    break

            if stop_search:
                break

        next_offset = offset + len(matches) if has_more else None
        return {
            "query": redact_sensitive_text(query),
            "relative_path": selected_relative.as_posix() or ".",
            "offset": offset,
            "page_size": page_size,
            "matches": matches,
            "returned_matches": len(matches),
            "files_scanned": files_scanned,
            "has_more": has_more,
            "next_offset": next_offset,
        }
