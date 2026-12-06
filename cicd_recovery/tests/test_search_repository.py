"""Tests for the read-only SearchRepositoryTool.

Place this file at tests/test_search_repository.py and run:
    python -m pytest tests/test_search_repository.py -v
"""

from pathlib import Path

import pytest

from agent_framework.tools.search_repository import SearchRepositoryTool


@pytest.fixture
def repo_root(tmp_path: Path) -> Path:
    """Create a small isolated repository for each test."""
    repository = tmp_path / "repository"
    (repository / "frontend" / "scripts").mkdir(parents=True)
    (repository / "frontend" / "src").mkdir(parents=True)
    (repository / "tests").mkdir(parents=True)
    return repository


@pytest.fixture
def tool(repo_root: Path) -> SearchRepositoryTool:
    return SearchRepositoryTool(repo_root=str(repo_root))


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_finds_matching_line_and_returns_relative_path(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    _write(
        repo_root / "frontend" / "scripts" / "build.js",
        "const config = 'runtime-config.json';\n",
    )

    result = tool.execute({"query": "runtime-config.json"})

    assert result["query"] == "runtime-config.json"
    assert result["returned_matches"] == 1
    assert result["has_more"] is False
    assert result["matches"] == [
        {
            "file_path": "frontend/scripts/build.js",
            "line_number": 1,
            "line": "const config = 'runtime-config.json';",
            "line_truncated": False,
        }
    ]


def test_search_is_case_insensitive(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    _write(repo_root / "frontend" / "src" / "config.js", "Runtime-Config.JSON\n")

    result = tool.execute({"query": "runtime-config.json"})

    assert result["returned_matches"] == 1
    assert result["matches"][0]["line_number"] == 1


def test_returns_all_matching_lines_from_same_file(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    _write(
        repo_root / "frontend" / "src" / "config.js",
        "first runtime-config.json reference\n"
        "no match here\n"
        "second runtime-config.json reference\n",
    )

    result = tool.execute({"query": "runtime-config.json"})

    assert [item["line_number"] for item in result["matches"]] == [1, 3]
    assert result["returned_matches"] == 2


def test_searches_multiple_files(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    _write(repo_root / "frontend" / "src" / "a.js", "needle in a\n")
    _write(repo_root / "frontend" / "src" / "b.js", "needle in b\n")

    result = tool.execute({"query": "needle"})

    assert {item["file_path"] for item in result["matches"]} == {
        "frontend/src/a.js",
        "frontend/src/b.js",
    }
    assert result["returned_matches"] == 2


def test_relative_path_limits_search_scope(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    _write(repo_root / "frontend" / "src" / "inside.js", "target\n")
    _write(repo_root / "tests" / "outside.js", "target\n")

    result = tool.execute(
        {"query": "target", "relative_path": "frontend"}
    )

    assert result["returned_matches"] == 1
    assert result["matches"][0]["file_path"] == "frontend/src/inside.js"


def test_empty_relative_path_searches_repository_root(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    _write(repo_root / "tests" / "sample.py", "root search target\n")

    result = tool.execute({"query": "root search target"})

    assert result["returned_matches"] == 1
    assert result["matches"][0]["file_path"] == "tests/sample.py"


def test_returns_correct_one_based_line_numbers(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    _write(
        repo_root / "tests" / "sample.txt",
        "first line\nsecond target line\nthird line\ntarget again\n",
    )

    result = tool.execute({"query": "target"})

    assert [item["line_number"] for item in result["matches"]] == [2, 4]


def test_no_matches_returns_empty_result(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    _write(repo_root / "tests" / "sample.txt", "nothing relevant\n")

    result = tool.execute({"query": "not-present"})

    assert result["query"] == "not-present"
    assert result["matches"] == []
    assert result["returned_matches"] == 0
    assert result["has_more"] is False
    assert result["next_offset"] is None


def test_rejects_non_dictionary_arguments(tool: SearchRepositoryTool) -> None:
    with pytest.raises(TypeError, match="dictionary"):
        tool.execute(["query", "needle"])  # type: ignore[arg-type]


@pytest.mark.parametrize("query", [None, 123, [], {}])
def test_rejects_non_string_query(
    tool: SearchRepositoryTool, query: object
) -> None:
    with pytest.raises(ValueError, match="query"):
        tool.execute({"query": query})


@pytest.mark.parametrize("query", ["", "   ", "\t\n"])
def test_rejects_empty_or_whitespace_query(
    tool: SearchRepositoryTool, query: str
) -> None:
    with pytest.raises(ValueError, match="query"):
        tool.execute({"query": query})


def test_rejects_non_string_relative_path(tool: SearchRepositoryTool) -> None:
    with pytest.raises(ValueError, match="relative_path"):
        tool.execute({"query": "needle", "relative_path": 123})


def test_rejects_absolute_search_path(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    with pytest.raises(ValueError, match="Absolute paths"):
        tool.execute({"query": "needle", "relative_path": str(repo_root)})


def test_rejects_parent_directory_traversal(
    tool: SearchRepositoryTool
) -> None:
    with pytest.raises(ValueError, match="outside the repository root"):
        tool.execute({"query": "needle", "relative_path": "../../outside"})


def test_rejects_nonexistent_search_directory(
    tool: SearchRepositoryTool
) -> None:
    with pytest.raises(ValueError, match="does not exist"):
        tool.execute({"query": "needle", "relative_path": "missing-folder"})


def test_rejects_file_as_search_directory(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    _write(repo_root / "sample.txt", "needle\n")

    with pytest.raises(ValueError, match="directory"):
        tool.execute({"query": "needle", "relative_path": "sample.txt"})


def test_skips_ignored_directories(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    _write(repo_root / "node_modules" / "package" / "index.js", "needle\n")
    _write(repo_root / ".git" / "config", "needle\n")
    _write(repo_root / "frontend" / "src" / "app.js", "needle\n")

    result = tool.execute({"query": "needle"})

    assert [item["file_path"] for item in result["matches"]] == [
        "frontend/src/app.js"
    ]


@pytest.mark.parametrize(
    "sensitive_name",
    [".env", ".env.local", ".env.production", "id_rsa", "id_ed25519", "credentials", "secrets.json"],
)
def test_skips_sensitive_filenames(
    repo_root: Path,
    tool: SearchRepositoryTool,
    sensitive_name: str,
) -> None:
    _write(repo_root / sensitive_name, "sensitive-search-token\n")
    _write(repo_root / "safe.txt", "sensitive-search-token in safe file\n")

    result = tool.execute({"query": "sensitive-search-token"})

    assert result["returned_matches"] == 1
    assert result["matches"][0]["file_path"] == "safe.txt"


def test_searches_files_larger_than_the_previous_file_size_cutoff(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    large_file = repo_root / "large.txt"
    large_file.write_text(
        ("ordinary content\n" * 18000) + "needle near the end\n",
        encoding="utf-8",
    )

    result = tool.execute({"query": "needle"})

    assert result["returned_matches"] == 1
    assert result["matches"][0]["file_path"] == "large.txt"
    assert result["matches"][0]["line_number"] == 18001



def test_skips_invalid_utf8_files(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    (repo_root / "binary.dat").write_bytes(b"needle\xff\xfe")
    _write(repo_root / "valid.txt", "needle in valid text\n")

    result = tool.execute({"query": "needle"})

    assert result["returned_matches"] == 1
    assert result["matches"][0]["file_path"] == "valid.txt"


def test_skips_symlink_to_file_outside_repository(
    tmp_path: Path, repo_root: Path, tool: SearchRepositoryTool
) -> None:
    outside_file = tmp_path / "outside-secret.txt"
    outside_file.write_text("external-needle\n", encoding="utf-8")

    link = repo_root / "external-link.txt"
    try:
        link.symlink_to(outside_file)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"Creating symlinks is not supported: {exc}")

    result = tool.execute({"query": "external-needle"})

    assert result["returned_matches"] == 0


def test_does_not_traverse_symlinked_directory(
    tmp_path: Path, repo_root: Path, tool: SearchRepositoryTool
) -> None:
    outside_dir = tmp_path / "outside-directory"
    _write(outside_dir / "secret.txt", "external-directory-needle\n")

    link = repo_root / "linked-directory"
    try:
        link.symlink_to(outside_dir, target_is_directory=True)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"Creating directory symlinks is not supported: {exc}")

    result = tool.execute({"query": "external-directory-needle"})

    assert result["returned_matches"] == 0


def test_search_paginates_all_matches_without_a_total_match_cap(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    _write(
        repo_root / "many.txt",
        "needle one\nneedle two\nneedle three\nneedle four\nneedle five\n",
    )

    collected = []
    offset = 0
    while True:
        page = tool.execute({"query": "needle", "offset": offset, "page_size": 2})
        collected.extend(page["matches"])
        if not page["has_more"]:
            assert page["next_offset"] is None
            break
        assert page["next_offset"] == offset + page["returned_matches"]
        offset = page["next_offset"]

    assert len(collected) == 5
    assert [item["line_number"] for item in collected] == [1, 2, 3, 4, 5]


def test_search_returns_full_matching_line_without_silent_truncation(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    long_line = "needle " + ("x" * 5000)
    _write(repo_root / "long.txt", long_line + "\n")

    result = tool.execute({"query": "needle"})

    assert result["matches"][0]["line"] == long_line
    assert result["matches"][0]["line_truncated"] is False


def test_search_rejects_invalid_pagination_arguments(
    tool: SearchRepositoryTool,
) -> None:
    with pytest.raises(ValueError, match="offset"):
        tool.execute({"query": "needle", "offset": -1})
    with pytest.raises(ValueError, match="page_size"):
        tool.execute({"query": "needle", "page_size": 0})



def test_results_are_returned_in_deterministic_file_order(
    repo_root: Path, tool: SearchRepositoryTool
) -> None:
    _write(repo_root / "zeta.txt", "needle\n")
    _write(repo_root / "alpha.txt", "needle\n")
    _write(repo_root / "middle.txt", "needle\n")

    result = tool.execute({"query": "needle"})

    assert [item["file_path"] for item in result["matches"]] == [
        "alpha.txt",
        "middle.txt",
        "zeta.txt",
    ]
