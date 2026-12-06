"""Tests for the read-only ListRepositoryFilesTool.

Recommended location:
    tests/test_list_repository_files.py

Run from the repository root:
    python -m pytest tests/test_list_repository_files.py -v

If saved at the repository root instead:
    python -m pytest test_list_repository_files.py -v
"""

from pathlib import Path

import pytest

from agent_framework.tools.list_repository_files import ListRepositoryFilesTool


@pytest.fixture
def repo_root(tmp_path: Path) -> Path:
    """Create a representative temporary repository for each test."""
    repository = tmp_path / "repository"

    files = {
        "README.md": "# Sample repository\n",
        "pyproject.toml": "[project]\nname = 'sample'\n",
        "frontend/scripts/build.js": "console.log('build');\n",
        "frontend/src/index.html": "<html></html>\n",
        ".github/workflows/frontend-ci.yml": "name: Frontend CI\n",
        ".git/config": "[core]\n",
        "node_modules/package/index.js": "module.exports = {};\n",
        "frontend/__pycache__/generated.py": "cached = True\n",
        ".venv/lib/site-packages/example.py": "example = True\n",
        ".terraform/providers/metadata.json": "{}\n",
        "frontend/.pytest_cache/README.md": "pytest cache\n",
    }

    for relative_name, contents in files.items():
        file_path = repository / relative_name
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(contents, encoding="utf-8")

    return repository


@pytest.fixture
def tool(repo_root: Path) -> ListRepositoryFilesTool:
    """Return a tool restricted to the temporary repository."""
    return ListRepositoryFilesTool(repo_root=str(repo_root))


def test_lists_files_and_directories_recursively(
    tool: ListRepositoryFilesTool,
) -> None:
    result = tool.execute({})

    assert "frontend" in result["directory_paths"]
    assert "frontend/scripts" in result["directory_paths"]
    assert "frontend/src" in result["directory_paths"]
    assert ".github" in result["directory_paths"]
    assert ".github/workflows" in result["directory_paths"]

    assert "README.md" in result["file_paths"]
    assert "pyproject.toml" in result["file_paths"]
    assert "frontend/scripts/build.js" in result["file_paths"]
    assert "frontend/src/index.html" in result["file_paths"]
    assert ".github/workflows/frontend-ci.yml" in result["file_paths"]


def test_returns_paths_relative_to_repository_root(
    repo_root: Path,
    tool: ListRepositoryFilesTool,
) -> None:
    result = tool.execute({})

    assert result["root"] == str(repo_root.resolve())
    assert result["requested_path"] == "."
    assert all(not Path(path).is_absolute() for path in result["file_paths"])
    assert all(not Path(path).is_absolute() for path in result["directory_paths"])
    assert all("\\" not in path for path in result["file_paths"])
    assert all("\\" not in path for path in result["directory_paths"])


def test_excludes_ignored_directories_recursively(
    tool: ListRepositoryFilesTool,
) -> None:
    result = tool.execute({})
    all_paths = result["directory_paths"] + result["file_paths"]

    ignored_names = {
        ".git",
        "__pycache__",
        "node_modules",
        ".venv",
        ".pytest_cache",
        ".terraform",
    }

    for path in all_paths:
        assert not (set(Path(path).parts) & ignored_names), path


def test_can_list_only_a_requested_subdirectory(
    tool: ListRepositoryFilesTool,
) -> None:
    result = tool.execute({"relative_path": "frontend"})

    assert result["requested_path"] == "frontend"
    assert result["directory_paths"] == ["frontend/scripts", "frontend/src"]
    assert result["file_paths"] == [
        "frontend/scripts/build.js",
        "frontend/src/index.html",
    ]
    assert all(path.startswith("frontend/") for path in result["directory_paths"])
    assert all(path.startswith("frontend/") for path in result["file_paths"])


def test_empty_relative_path_defaults_to_repository_root(
    tool: ListRepositoryFilesTool,
) -> None:
    result = tool.execute({"relative_path": ""})

    assert result["requested_path"] == "."
    assert "README.md" in result["file_paths"]


def test_none_relative_path_defaults_to_repository_root(
    tool: ListRepositoryFilesTool,
) -> None:
    result = tool.execute({"relative_path": None})

    assert result["requested_path"] == "."
    assert "README.md" in result["file_paths"]


def test_rejects_non_dictionary_arguments(tool: ListRepositoryFilesTool) -> None:
    with pytest.raises(TypeError, match="Arguments must be a dictionary"):
        tool.execute(["frontend"])


@pytest.mark.parametrize("relative_path", [123, [], {}, True])
def test_rejects_non_string_relative_path(
    tool: ListRepositoryFilesTool,
    relative_path: object,
) -> None:
    with pytest.raises(TypeError, match="relative_path must be a string"):
        tool.execute({"relative_path": relative_path})


def test_rejects_absolute_directory_path(
    repo_root: Path,
    tool: ListRepositoryFilesTool,
) -> None:
    with pytest.raises(ValueError, match="Absolute paths are not allowed"):
        tool.execute({"relative_path": str(repo_root / "frontend")})


def test_rejects_path_traversal_outside_repository(
    tool: ListRepositoryFilesTool,
) -> None:
    with pytest.raises(ValueError, match="outside the repository root"):
        tool.execute({"relative_path": "../../outside"})


def test_rejects_file_when_directory_is_expected(
    tool: ListRepositoryFilesTool,
) -> None:
    with pytest.raises(ValueError, match="not a directory"):
        tool.execute({"relative_path": "README.md"})


def test_rejects_nonexistent_directory(
    tool: ListRepositoryFilesTool,
) -> None:
    with pytest.raises(ValueError, match="not a directory"):
        tool.execute({"relative_path": "does-not-exist"})


@pytest.mark.parametrize(
    "relative_path",
    [".git", "node_modules", "frontend/__pycache__", ".venv", ".terraform"],
)
def test_rejects_explicit_request_for_ignored_directory(
    tool: ListRepositoryFilesTool,
    relative_path: str,
) -> None:
    with pytest.raises(ValueError, match="excluded directory"):
        tool.execute({"relative_path": relative_path})


def test_does_not_follow_symlinked_directory(
    tmp_path: Path,
    repo_root: Path,
    tool: ListRepositoryFilesTool,
) -> None:
    outside_dir = tmp_path / "outside-directory"
    outside_dir.mkdir()
    (outside_dir / "private.txt").write_text("private", encoding="utf-8")

    link = repo_root / "external-directory"
    try:
        link.symlink_to(outside_dir, target_is_directory=True)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"Creating symlinks is not supported in this environment: {exc}")

    result = tool.execute({})
    all_paths = result["directory_paths"] + result["file_paths"]

    assert "external-directory" not in all_paths
    assert "external-directory/private.txt" not in all_paths


def test_does_not_return_symlinked_file(
    tmp_path: Path,
    repo_root: Path,
    tool: ListRepositoryFilesTool,
) -> None:
    outside_file = tmp_path / "outside-secret.txt"
    outside_file.write_text("secret", encoding="utf-8")

    link = repo_root / "external-file.txt"
    try:
        link.symlink_to(outside_file)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"Creating symlinks is not supported in this environment: {exc}")

    result = tool.execute({})

    assert "external-file.txt" not in result["file_paths"]


def test_rejects_selected_directory_symlink_that_resolves_outside_repository(
    tmp_path: Path,
    repo_root: Path,
    tool: ListRepositoryFilesTool,
) -> None:
    outside_dir = tmp_path / "outside-selected-directory"
    outside_dir.mkdir()

    link = repo_root / "external-directory"
    try:
        link.symlink_to(outside_dir, target_is_directory=True)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"Creating symlinks is not supported in this environment: {exc}")

    with pytest.raises(ValueError, match="outside the repository root"):
        tool.execute({"relative_path": "external-directory"})


def test_listing_paginates_without_a_total_result_cap(
    tmp_path: Path,
    tool: ListRepositoryFilesTool,
) -> None:
    many_dir = tool._repo_root / "many"
    many_dir.mkdir()
    for index in range(25):
        (many_dir / f"file-{index:02d}.txt").write_text("data", encoding="utf-8")

    collected = []
    offset = 0
    while True:
        page = tool.execute({"offset": offset, "page_size": 7})
        collected.extend(page["entries"])
        if not page["has_more"]:
            assert page["next_offset"] is None
            break
        assert page["next_offset"] == offset + page["returned_results"]
        offset = page["next_offset"]

    paths = [entry["path"] for entry in collected]
    assert len(paths) == len(set(paths))
    assert "many" in paths
    assert all(f"many/file-{index:02d}.txt" in paths for index in range(25))


def test_listing_rejects_invalid_pagination_arguments(
    tool: ListRepositoryFilesTool,
) -> None:
    with pytest.raises(ValueError, match="offset"):
        tool.execute({"offset": -1})
    with pytest.raises(ValueError, match="page_size"):
        tool.execute({"page_size": 0})



def test_returns_deterministic_sorted_entries(
    tool: ListRepositoryFilesTool,
) -> None:
    first = tool.execute({})
    second = tool.execute({})

    assert first["directory_paths"] == second["directory_paths"]
    assert first["file_paths"] == second["file_paths"]


def test_constructor_rejects_nonexistent_repository(tmp_path: Path) -> None:
    missing_root = tmp_path / "does-not-exist"

    with pytest.raises(ValueError, match="does not exist"):
        ListRepositoryFilesTool(repo_root=str(missing_root))


def test_constructor_rejects_file_as_repository_root(tmp_path: Path) -> None:
    not_a_directory = tmp_path / "repository.txt"
    not_a_directory.write_text("not a directory", encoding="utf-8")

    with pytest.raises(ValueError, match="not a directory"):
        ListRepositoryFilesTool(repo_root=str(not_a_directory))
