from pathlib import Path

import pytest

from agent_framework.tools.inspect_file import InspectFileTool


@pytest.fixture

def repo_root(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text(
        "line 1\nline 2\nline 3\nline 4\nline 5\n",
        encoding="utf-8",
    )
    return tmp_path


def test_reads_first_page_and_returns_pagination_metadata(repo_root: Path) -> None:
    tool = InspectFileTool(str(repo_root))

    result = tool.execute({"file_path": "src/app.py", "max_lines": 2})

    assert result["contents"] == "line 1\nline 2\n"
    assert result["start_line"] == 1
    assert result["end_line"] == 2
    assert result["has_more"] is True
    assert result["next_start_line"] == 3


def test_reads_following_page(repo_root: Path) -> None:
    tool = InspectFileTool(str(repo_root))

    result = tool.execute(
        {"file_path": "src/app.py", "start_line": 3, "max_lines": 2}
    )

    assert result["contents"] == "line 3\nline 4\n"
    assert result["start_line"] == 3
    assert result["end_line"] == 4
    assert result["has_more"] is True
    assert result["next_start_line"] == 5


def test_reads_final_page_without_more_pages(repo_root: Path) -> None:
    tool = InspectFileTool(str(repo_root))

    result = tool.execute(
        {"file_path": "src/app.py", "start_line": 5, "max_lines": 2}
    )

    assert result["contents"] == "line 5\n"
    assert result["end_line"] == 5
    assert result["has_more"] is False
    assert result["next_start_line"] is None


def test_file_larger_than_100kb_is_read_in_pages(repo_root: Path) -> None:
    large_file = repo_root / "large.log"
    line = ("x" * 1023) + "\n"
    large_file.write_text(line * 150, encoding="utf-8")
    assert large_file.stat().st_size > 100 * 1024

    tool = InspectFileTool(str(repo_root))
    result = tool.execute({"file_path": "large.log", "max_lines": 10})

    assert result["size_bytes"] > 100 * 1024
    assert result["contents"].count("\n") == 10
    assert result["has_more"] is True
    assert result["next_start_line"] == 11


def test_rejects_absolute_path(repo_root: Path) -> None:
    tool = InspectFileTool(str(repo_root))
    absolute_path = repo_root / "src" / "app.py"

    with pytest.raises(ValueError, match="repository-relative path"):
        tool.execute({"file_path": str(absolute_path)})


def test_rejects_path_traversal_outside_repository(repo_root: Path) -> None:
    tool = InspectFileTool(str(repo_root))

    with pytest.raises(ValueError, match="outside the repository root"):
        tool.execute({"file_path": "../outside.txt"})


def test_reports_missing_repository_relative_file(repo_root: Path) -> None:
    tool = InspectFileTool(str(repo_root))

    with pytest.raises(ValueError, match="does not exist: src/missing.py"):
        tool.execute({"file_path": "src/missing.py"})


def test_rejects_sensitive_paths(repo_root: Path) -> None:
    (repo_root / ".env").write_text("TOKEN=secret", encoding="utf-8")
    tool = InspectFileTool(str(repo_root))

    with pytest.raises(ValueError, match="sensitive repository files"):
        tool.execute({"file_path": ".env"})


@pytest.mark.parametrize(
    "arguments",
    [
        {"file_path": "src/app.py", "start_line": 0},
        {"file_path": "src/app.py", "start_line": True},
        {"file_path": "src/app.py", "max_lines": 0},
        {"file_path": "src/app.py", "max_lines": False},
    ],
)
def test_rejects_invalid_pagination_arguments(
    repo_root: Path,
    arguments: dict[str, object],
) -> None:
    tool = InspectFileTool(str(repo_root))

    with pytest.raises(ValueError):
        tool.execute(arguments)  # type: ignore[arg-type]


def test_start_line_after_end_of_file_returns_empty_page(repo_root: Path) -> None:
    tool = InspectFileTool(str(repo_root))

    result = tool.execute({"file_path": "src/app.py", "start_line": 99})

    assert result["contents"] == ""
    assert result["end_line"] is None
    assert result["has_more"] is False
    assert result["next_start_line"] is None


def test_rejects_non_utf8_file(repo_root: Path) -> None:
    binary_file = repo_root / "binary.dat"
    binary_file.write_bytes(b"\xff\xfe\xfa")
    tool = InspectFileTool(str(repo_root))

    with pytest.raises(ValueError, match="not valid UTF-8 text"):
        tool.execute({"file_path": "binary.dat"})
