from pathlib import Path

import pytest

from agent_framework.tools.inspect_file import InspectFileTool


@pytest.fixture

def repo_root(tmp_path: Path) -> Path:
    """Create a small temporary repository for each test."""
    repository = tmp_path / "repository"
    (repository / "frontend" / "scripts").mkdir(parents=True)
    (repository / "frontend" / "scripts" / "build.js").write_text("console.log('build started');\n",encoding="utf-8",)
    return repository


@pytest.fixture

def tool(repo_root: Path) -> InspectFileTool:
    """Return an InspectFileTool restricted to the temporary repository."""
    return InspectFileTool(repo_root=str(repo_root))


def test_reads_file_inside_repository(tool: InspectFileTool) -> None:
    result = tool.execute({"file_path": "frontend/scripts/build.js"})

    assert result["file_path"] == "frontend/scripts/build.js"
    assert result["contents"] == "console.log('build started');\n"
    assert result["size_bytes"] == len(
        "console.log('build started');\n".encode("utf-8")
    )


def test_rejects_non_dictionary_arguments(tool: InspectFileTool) -> None:
    with pytest.raises(TypeError, match="Arguments must be a dictionary"):
        tool.execute(["frontend/scripts/build.js"])  # type: ignore[arg-type]


@pytest.mark.parametrize("file_path", [None, "", "   ", 123])
def test_rejects_missing_or_invalid_file_path(
    tool: InspectFileTool,
    file_path: object,
) -> None:
    with pytest.raises(ValueError, match="file_path"):
        tool.execute({"file_path": file_path})  # type: ignore[dict-item]


def test_rejects_absolute_path_outside_repository(
    tmp_path: Path,
    tool: InspectFileTool,
) -> None:
    outside_path = tmp_path / "outside.txt"
    outside_path.write_text("outside", encoding="utf-8")

    with pytest.raises(ValueError, match="outside the repository root"):
        tool.execute({"file_path": str(outside_path)})


def test_rejects_path_traversal_outside_repository(tool: InspectFileTool) -> None:
    with pytest.raises(ValueError, match="outside the repository root"):
        tool.execute({"file_path": "../../outside-secret.txt"})


def test_rejects_nonexistent_file(tool: InspectFileTool) -> None:
    with pytest.raises(ValueError, match="not a file"):
        tool.execute({"file_path": "frontend/missing.js"})


def test_rejects_directory_instead_of_file(tool: InspectFileTool) -> None:
    with pytest.raises(ValueError, match="not a file"):
        tool.execute({"file_path": "frontend/scripts"})


def test_reads_large_file_by_page(
    repo_root: Path,
    tool: InspectFileTool,
) -> None:
    large_file = repo_root / "large.txt"
    large_file.write_text("x" * 3000, encoding="utf-8")

    result = tool.execute({"file_path": "large.txt", "max_lines": 1})

    assert result["contents"] == "x" * 3000
    assert result["start_line"] == 1
    assert result["end_line"] == 1


def test_rejects_non_utf8_file(repo_root: Path, tool: InspectFileTool) -> None:
    binary_file = repo_root / "binary.dat"
    binary_file.write_bytes(b"\xff\xfe\xfa")

    with pytest.raises(ValueError, match="not valid UTF-8 text"):
        tool.execute({"file_path": "binary.dat"})


def test_rejects_symlink_that_points_outside_repository(
    tmp_path: Path,
    repo_root: Path,
    tool: InspectFileTool,
) -> None:
    outside_file = tmp_path / "outside-secret.txt"
    outside_file.write_text("do not expose this", encoding="utf-8")

    link = repo_root / "external-link.txt"
    try:
        link.symlink_to(outside_file)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"Creating symlinks is not supported in this environment: {exc}")

    with pytest.raises(ValueError, match="outside the repository root"):
        tool.execute({"file_path": "external-link.txt"})


def test_constructor_rejects_nonexistent_repository(tmp_path: Path) -> None:
    missing_root = tmp_path / "does-not-exist"

    with pytest.raises(ValueError, match="does not exist"):
        InspectFileTool(repo_root=str(missing_root))


def test_constructor_rejects_file_as_repository_root(tmp_path: Path) -> None:
    not_a_directory = tmp_path / "repository.txt"
    not_a_directory.write_text("not a directory", encoding="utf-8")

    with pytest.raises(ValueError, match="not a directory"):
        InspectFileTool(repo_root=str(not_a_directory))
