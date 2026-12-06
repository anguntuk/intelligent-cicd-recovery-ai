"""Read-only, paginated listing of repository files and directories."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterator

from agent_framework.safety.policy import ToolAccessLevel
from agent_framework.safety.repository_access import is_sensitive_path
from agent_framework.tools.base import BaseTool


LIST_REPOSITORY_FILES_SCHEMA = {
    "type": "object",
    "properties": {
        "relative_path": {
            "type": "string",
            "description": "Optional directory inside the repository. Defaults to the repository root.",
        },
        "offset": {
            "type": "integer",
            "minimum": 0,
            "description": "Zero-based offset into the deterministic directory/file listing. Use next_offset from the prior page.",
        },
        "page_size": {
            "type": "integer",
            "minimum": 1,
            "description": "Number of entries to return in this response. This is a page size, not a total-result cap; continue while has_more is true.",
        },
    },
    "required": [],
    "additionalProperties": False,
}


class ListRepositoryFilesTool(BaseTool):
    """List repository-relative paths with offset pagination and safety filtering."""

    IGNORED_DIRECTORIES = {
        ".git",
        "__pycache__",
        "node_modules",
        ".venv",
        ".pytest_cache",
        ".terraform",
    }
    DEFAULT_PAGE_SIZE = 200

    def __init__(self, repo_root: str):
        resolved_root = Path(repo_root).resolve()
        if not resolved_root.exists():
            raise ValueError("Repository root does not exist")
        if not resolved_root.is_dir():
            raise ValueError("Repository root is not a directory")

        self._repo_root = resolved_root
        super().__init__(
            name="list_repository_files",
            description=(
                "List files and directories recursively inside the repository. "
                "Results are paginated, with no total-result cap. Use next_offset "
                "to retrieve every page. Generated, dependency, symlinked and "
                "sensitive paths are excluded."
            ),
            parameters_schema=LIST_REPOSITORY_FILES_SCHEMA,
            access_level=ToolAccessLevel.READ_ONLY,
            cacheable=True,
        )

    def _iter_entries(self, requested_path: Path) -> Iterator[dict[str, str]]:
        def raise_walk_error(error: OSError) -> None:
            raise error

        for current_root, dirnames, filenames in os.walk(
            requested_path,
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

            for directory_name in dirnames:
                directory_path = current_directory / directory_name
                yield {
                    "type": "directory",
                    "path": directory_path.relative_to(self._repo_root).as_posix(),
                }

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
                yield {"type": "file", "path": relative_file.as_posix()}

    def execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(arguments, dict):
            raise TypeError("Arguments must be a dictionary")

        relative_path_value = arguments.get("relative_path", ".")
        if relative_path_value is None or relative_path_value == "":
            relative_path_value = "."
        if not isinstance(relative_path_value, str):
            raise TypeError("relative_path must be a string")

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
            raise ValueError("Requested path is inside an excluded directory")

        try:
            requested_path = (self._repo_root / relative_path).resolve()
        except (OSError, RuntimeError) as exc:
            raise ValueError("Unable to resolve requested directory") from exc

        if not requested_path.is_relative_to(self._repo_root):
            raise ValueError("Requested path is outside the repository root")

        selected_relative = requested_path.relative_to(self._repo_root)
        if is_sensitive_path(selected_relative):
            raise ValueError("Requested path is inside an excluded directory or is sensitive")
        if not requested_path.is_dir():
            raise ValueError("Requested path is not a directory")

        entries: list[dict[str, str]] = []
        has_more = False
        encountered = 0

        for entry in self._iter_entries(requested_path):
            if encountered < offset:
                encountered += 1
                continue
            if len(entries) >= page_size:
                has_more = True
                break
            entries.append(entry)
            encountered += 1

        directory_paths = [item["path"] for item in entries if item["type"] == "directory"]
        file_paths = [item["path"] for item in entries if item["type"] == "file"]
        next_offset = offset + len(entries) if has_more else None

        return {
            "root": str(self._repo_root),
            "requested_path": selected_relative.as_posix() or ".",
            "offset": offset,
            "page_size": page_size,
            "entries": entries,
            "directory_paths": directory_paths,
            "file_paths": file_paths,
            "returned_results": len(entries),
            "has_more": has_more,
            "next_offset": next_offset,
        }
