"""Read-only tool for listing repository files and directories."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from agent_framework.safety.policy import ToolAccessLevel
from agent_framework.safety.repository_access import is_sensitive_path
from agent_framework.tools.base import BaseTool


LIST_REPOSITORY_FILES_SCHEMA = {
    "type": "object",
    "properties": {
        "relative_path": {
            "type": "string",
            "description": (
                "Optional directory inside the repository to explore. "
                "Defaults to the repository root."
            ),
        }
    },
    "required": [],
    "additionalProperties": False,
}


class ListRepositoryFilesTool(BaseTool):
    """List repository-relative paths without reading file contents."""

    IGNORED_DIRECTORIES = {
        ".git",
        "__pycache__",
        "node_modules",
        ".venv",
        ".pytest_cache",
        ".terraform",
    }
    MAX_RESULTS = 500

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
                "List files and directories inside the repository, "
                "excluding generated, dependency, and sensitive paths"
            ),
            parameters_schema=LIST_REPOSITORY_FILES_SCHEMA,
            access_level=ToolAccessLevel.READ_ONLY,
        )

    def execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """List bounded file and directory paths under the selected directory."""

        if not isinstance(arguments, dict):
            raise TypeError("Arguments must be a dictionary")

        relative_path_value = arguments.get("relative_path", ".")
        if relative_path_value is None or relative_path_value == "":
            relative_path_value = "."
        if not isinstance(relative_path_value, str):
            raise TypeError("relative_path must be a string")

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

        file_paths: list[str] = []
        directory_paths: list[str] = []
        limit_reached = False

        def raise_walk_error(error: OSError) -> None:
            raise error

        for current_root, dirnames, filenames in os.walk(
            requested_path,
            topdown=True,
            followlinks=False,
            onerror=raise_walk_error,
        ):
            current_directory = Path(current_root)

            # Prune excluded and sensitive directories before descent.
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

            for directory_name in dirnames:
                directory_path = current_directory / directory_name
                if len(file_paths) + len(directory_paths) >= self.MAX_RESULTS:
                    limit_reached = True
                    break
                directory_paths.append(
                    directory_path.relative_to(self._repo_root).as_posix()
                )

            if limit_reached:
                break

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

                if len(file_paths) + len(directory_paths) >= self.MAX_RESULTS:
                    limit_reached = True
                    break

                file_paths.append(relative_file.as_posix())

            if limit_reached:
                break

        return {
            "root": str(self._repo_root),
            "requested_path": selected_relative.as_posix() or ".",
            "directory_paths": directory_paths,
            "file_paths": file_paths,
            "total_results": len(directory_paths) + len(file_paths),
            "limit_reached": limit_reached,
        }
