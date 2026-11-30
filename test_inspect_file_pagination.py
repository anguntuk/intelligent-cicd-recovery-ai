from pathlib import Path

import pytest

from agent_framework.tools.inspect_file import InspectFileTool


@pytest.fixture
def repo_root(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
    return tmp_path


def test_reads_repository_relative_file(repo_root: Path) -> None:
    result = InspectFileTool(str(repo_root)).execute({"file_path": "src/app.py"})
    assert result["file_path"] == "src/app.py"
    assert result["contents"] == "print('ok')\n"
    assert result["start_line"] == 1
    assert result["end_line"] == 1
    assert result["has_more"] is False


def test_accepts_absolute_path_only_inside_repository(repo_root: Path, tmp_path: Path) -> None:
    tool = InspectFileTool(str(repo_root))
    inside = tool.execute({"file_path": str(repo_root / "src" / "app.py")})
    assert inside["file_path"] == "src/app.py"

    outside = repo_root.parent / "outside.py"
    outside.write_text("no", encoding="utf-8")
    with pytest.raises(ValueError, match="outside the repository root"):
        tool.execute({"file_path": str(outside)})


def test_missing_file_returns_specific_error(repo_root: Path) -> None:
    tool = InspectFileTool(str(repo_root))
    with pytest.raises(ValueError, match="Requested path is not a file: src/missing.py"):
        tool.execute({"file_path": "src/missing.py"})


def test_rejects_sensitive_path(repo_root: Path) -> None:
    (repo_root / ".env").write_text("password=do-not-read", encoding="utf-8")
    tool = InspectFileTool(str(repo_root))
    with pytest.raises(ValueError, match="sensitive repository files"):
        tool.execute({"file_path": ".env"})


def test_reads_large_file_in_pages_without_total_file_size_limit(repo_root: Path) -> None:
    large = repo_root / "large.log"
    lines = [f"line-{i:04d}-" + ("x" * 500) + "\n" for i in range(1, 601)]
    large.write_text("".join(lines), encoding="utf-8")
    assert large.stat().st_size > 100 * 1024

    tool = InspectFileTool(str(repo_root))
    first = tool.execute({"file_path": "large.log", "max_lines": 250})
    assert first["start_line"] == 1
    assert first["end_line"] == 250
    assert first["has_more"] is True
    assert first["next_start_line"] == 251
    assert first["contents"].startswith("line-0001-")

    second = tool.execute({"file_path": "large.log", "start_line": first["next_start_line"], "max_lines": 250})
    assert second["start_line"] == 251
    assert second["end_line"] == 500
    assert second["has_more"] is True
    assert second["next_start_line"] == 501

    final = tool.execute({"file_path": "large.log", "start_line": second["next_start_line"], "max_lines": 250})
    assert final["start_line"] == 501
    assert final["end_line"] == 600
    assert final["has_more"] is False
    assert final["next_start_line"] is None


def test_validates_pagination_arguments(repo_root: Path) -> None:
    tool = InspectFileTool(str(repo_root))
    with pytest.raises(ValueError, match="start_line must be a positive integer"):
        tool.execute({"file_path": "src/app.py", "start_line": 0})
    with pytest.raises(ValueError, match="max_lines must be a positive integer"):
        tool.execute({"file_path": "src/app.py", "max_lines": -1})
