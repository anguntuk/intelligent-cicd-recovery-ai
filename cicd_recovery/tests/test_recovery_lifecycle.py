from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from cicd_recovery.recovery.lifecycle import (
    ALLOWED_FILES,
    FAILURE_MESSAGE,
    NEW_TITLE,
    OLD_TITLE,
    RecoveryNotApplicable,
    RecoveryValidationError,
    prepare_recovery_candidate,
    review_recovery_candidate,
)


HTML = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <title>{OLD_TITLE}</title>
  </head>
  <body><h1>Frontend Demo</h1></body>
</html>
"""
APP_TEST = r"""const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

test('frontend entry page exists and has a title', () => {
  const page = fs.readFileSync(path.join(__dirname, '..', 'src', 'index.html'), 'utf8');
  assert.match(page, /<title>CI\/CD Recovery Demo<\/title>/);
});
"""
KNOWN_ISSUE_TEST = f"""const test = require('node:test');
const assert = require('node:assert/strict');

test('known issue demo: frontend title expectation mismatch', () => {{
  const actualTitle = '{OLD_TITLE}';
  const expectedTitle = '{NEW_TITLE}';

  assert.equal(
    actualTitle,
    expectedTitle,
    '{FAILURE_MESSAGE}'
  );
}});
"""


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=root, text=True, capture_output=True, check=True
    )
    return result.stdout.strip()


def _make_repo(root: Path) -> str:
    (root / "pyproject.toml").write_text("[project]\nname='sample'\n", encoding="utf-8")
    frontend = root / "frontend"
    (frontend / "src").mkdir(parents=True)
    (frontend / "test").mkdir(parents=True)
    (frontend / "package.json").write_text(
        json.dumps({"scripts": {"test": "node --test", "build": "node scripts/build.js"}}),
        encoding="utf-8",
    )
    (frontend / "src/index.html").write_text(HTML, encoding="utf-8")
    (frontend / "test/app.test.js").write_text(APP_TEST, encoding="utf-8")
    (frontend / "test/known-issue-demo.test.js").write_text(KNOWN_ISSUE_TEST, encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "feature/recovery-demo"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "fixture"], cwd=root, check=True)
    return _git(root, "rev-parse", "HEAD")


def _diagnosis(path: Path, sha: str, *, category: str = "test_failure") -> None:
    payload = {
        "schema_version": 3,
        "mode": "generic_language_independent_failure_classification",
        "repository": "sample/project",
        "routing": {
            "human_approval_required": False,
            "remediation_allowed": False,
            "commit_allowed": False,
            "push_allowed": False,
            "ci_retry_allowed": False,
        },
        "workflow_run": {
            "id": 12345,
            "name": "Frontend CI",
            "conclusion": "failure",
            "head_sha": sha,
            "head_branch": "feature/recovery-demo",
        },
        "analyses": [
            {
                "job_name": "Node.js frontend CI",
                "job_conclusion": "failure",
                "failed_steps": [{"name": "Run tests", "conclusion": "failure", "number": 4}],
                "classification": {
                    "status": "classified",
                    "category": category,
                    "matched_rule_ids": ["generic_test_failure"],
                    "signals": [{"signal_id": "test.execution_failed", "strength": "high", "evidence": []}],
                },
                "sanitized_log_excerpt": (
                    f"AssertionError: {FAILURE_MESSAGE}\n"
                    f"+ actual - expected\n+ '{OLD_TITLE}'\n- '{NEW_TITLE}'"
                ),
            }
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def _passed_validation(_root: Path) -> list[dict[str, object]]:
    return [
        {"command": "npm test", "exit_code": 0, "passed": True, "stdout": "2 tests passed", "stderr": ""},
        {"command": "npm run build", "exit_code": 0, "passed": True, "stdout": "build passed", "stderr": ""},
    ]


def test_prepare_candidate_creates_hashed_context_and_patch(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    sha = _make_repo(source)
    diagnosis = tmp_path / "diagnosis.json"
    _diagnosis(diagnosis, sha)

    result = prepare_recovery_candidate(
        source,
        diagnosis,
        tmp_path / "output",
        repository="sample/project",
        source_run_id="12345",
        source_sha=sha,
        source_branch="feature/recovery-demo",
        validation_runner=_passed_validation,
    )

    assert result["eligible"] is True
    assert result["disposition"] == "recoverable"
    artifact = Path(result["artifact_directory"])
    context = json.loads((artifact / "approval-context.json").read_text())
    patch = (artifact / "patch.diff").read_bytes()
    validation = (artifact / "validation-report.json").read_bytes()
    assert context["patch"]["sha256"] == hashlib.sha256(patch).hexdigest()
    assert context["validation"]["report_sha256"] == hashlib.sha256(validation).hexdigest()
    assert context["candidate"]["recipe_id"] == "frontend_title_mismatch_v2"
    assert (source / "frontend/src/index.html").read_text().find(NEW_TITLE) >= 0
    assert result["commit_performed"] is False
    assert result["push_performed"] is False
    assert result["ci_retry_triggered"] is False


def test_dirty_workspace_is_blocked_and_never_routed_as_no_recipe(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    sha = _make_repo(source)
    diagnosis = tmp_path / "diagnosis.json"
    _diagnosis(diagnosis, sha)
    (source / "untracked-build-output.txt").write_text("generated during dependency install")

    result = prepare_recovery_candidate(
        source,
        diagnosis,
        tmp_path / "output",
        repository="sample/project",
        source_run_id="12345",
        source_sha=sha,
        source_branch="feature/recovery-demo",
        validation_runner=_passed_validation,
    )

    assert result["eligible"] is False
    assert result["status"] == "blocked_workspace_precondition"
    assert result["disposition"] == "blocked"
    assert result["recipe_id"] == "frontend_title_mismatch_v2"
    assert "must start clean" in result["message"]
    assert not (tmp_path / "output/artifact/approval-context.json").exists()


def test_unknown_or_different_failure_stays_read_only(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    sha = _make_repo(source)
    diagnosis = tmp_path / "diagnosis.json"
    _diagnosis(diagnosis, sha, category="unknown_failure")
    before = {path: (source / path).read_bytes() for path in ALLOWED_FILES}

    result = prepare_recovery_candidate(
        source,
        diagnosis,
        tmp_path / "output",
        repository="sample/project",
        source_run_id="12345",
        source_sha=sha,
        source_branch="feature/recovery-demo",
        validation_runner=_passed_validation,
    )

    assert result["eligible"] is False
    assert result["status"] == "not_applicable_read_only"
    assert result["disposition"] == "investigation_required"
    assert result["recipe_id"] is None
    assert {path: (source / path).read_bytes() for path in ALLOWED_FILES} == before


def test_candidate_validation_failure_rolls_back_and_never_creates_approval_context(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    sha = _make_repo(source)
    diagnosis = tmp_path / "diagnosis.json"
    _diagnosis(diagnosis, sha)
    before = {path: (source / path).read_bytes() for path in ALLOWED_FILES}

    def failed_validation(_root: Path) -> list[dict[str, object]]:
        return [{"command": "npm test", "exit_code": 1, "passed": False, "stderr": "failure"}]

    output = tmp_path / "output"
    with pytest.raises(RecoveryValidationError):
        prepare_recovery_candidate(
            source,
            diagnosis,
            output,
            repository="sample/project",
            source_run_id="12345",
            source_sha=sha,
            source_branch="feature/recovery-demo",
            validation_runner=failed_validation,
        )

    assert {path: (source / path).read_bytes() for path in ALLOWED_FILES} == before
    assert not (output / "artifact/approval-context.json").exists()


def test_patch_review_reapplies_exact_patch_and_generates_second_stage_evidence(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    sha = _make_repo(source)
    diagnosis = tmp_path / "diagnosis.json"
    _diagnosis(diagnosis, sha)
    prepared = prepare_recovery_candidate(
        source,
        diagnosis,
        tmp_path / "prepared",
        repository="sample/project",
        source_run_id="12345",
        source_sha=sha,
        source_branch="feature/recovery-demo",
        validation_runner=_passed_validation,
    )
    assert prepared["eligible"] is True

    review_source = tmp_path / "review-source"
    subprocess.run(["git", "clone", "-q", str(source), str(review_source)], check=True)
    reviewed = review_recovery_candidate(
        review_source,
        Path(prepared["artifact_directory"]),
        tmp_path / "review-output",
        repository="sample/project",
        source_run_id="12345",
        source_sha=sha,
        source_branch="feature/recovery-demo",
        validation_runner=_passed_validation,
    )

    reviewed_artifact = Path(reviewed["artifact_directory"])
    context = json.loads((reviewed_artifact / "approval-context.json").read_text())
    review = json.loads((reviewed_artifact / "review-report.json").read_text())
    assert context["review"]["status"] == "approved"
    assert context["review"]["report_sha256"] == hashlib.sha256(
        (reviewed_artifact / "review-report.json").read_bytes()
    ).hexdigest()
    assert review["policy_checks"]["allowlisted_paths_only"] is True
    assert review["policy_checks"]["tests_not_skipped_or_focused"] is True
    assert reviewed["commit_performed"] is False
    assert reviewed["push_performed"] is False


def test_prepare_candidate_supports_repository_with_nested_cicd_recovery_package(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "cicd_recovery").mkdir()
    (source / "cicd_recovery" / "pyproject.toml").write_text(
        "[project]\nname='sample-controller'\n", encoding="utf-8"
    )
    sha = _make_repo(source)
    # This fixture has both a root manifest (from _make_repo) and the nested
    # package manifest. Remove the root one to match the uploaded repository.
    (source / "pyproject.toml").unlink()
    subprocess.run(["git", "add", "-u"], cwd=source, check=True)
    subprocess.run(["git", "commit", "--amend", "-qm", "nested package manifest"], cwd=source, check=True)
    sha = _git(source, "rev-parse", "HEAD")
    diagnosis = tmp_path / "diagnosis.json"
    _diagnosis(diagnosis, sha)

    result = prepare_recovery_candidate(
        source,
        diagnosis,
        tmp_path / "output",
        repository="sample/project",
        source_run_id="12345",
        source_sha=sha,
        source_branch="feature/recovery-demo",
        validation_runner=_passed_validation,
    )

    assert result["eligible"] is True
    assert result["status"] == "validated_pending_remediation_approval"


def test_prepare_candidate_rejects_validation_script_mutating_allowlisted_patch(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    sha = _make_repo(source)
    diagnosis = tmp_path / "diagnosis.json"
    _diagnosis(diagnosis, sha)
    before = {path: (source / path).read_bytes() for path in ALLOWED_FILES}

    def mutating_validation(root: Path) -> list[dict[str, object]]:
        target = root / "frontend/src/index.html"
        target.write_bytes(target.read_bytes() + b"\n")
        return _passed_validation(root)

    with pytest.raises(RecoveryValidationError, match="mutated the recovery patch"):
        prepare_recovery_candidate(
            source,
            diagnosis,
            tmp_path / "output",
            repository="sample/project",
            source_run_id="12345",
            source_sha=sha,
            source_branch="feature/recovery-demo",
            validation_runner=mutating_validation,
        )

    assert {path: (source / path).read_bytes() for path in ALLOWED_FILES} == before
    assert not (tmp_path / "output/artifact/approval-context.json").exists()


def test_prepare_candidate_rejects_generic_report_that_authorizes_remediation(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    sha = _make_repo(source)
    diagnosis = tmp_path / "diagnosis.json"
    _diagnosis(diagnosis, sha)
    payload = json.loads(diagnosis.read_text(encoding="utf-8"))
    payload["routing"]["remediation_allowed"] = True
    diagnosis.write_text(json.dumps(payload), encoding="utf-8")

    result = prepare_recovery_candidate(
        source,
        diagnosis,
        tmp_path / "output",
        repository="sample/project",
        source_run_id="12345",
        source_sha=sha,
        source_branch="feature/recovery-demo",
        validation_runner=_passed_validation,
    )

    assert result["eligible"] is False
    assert result["status"] == "not_applicable_read_only"
    assert result["disposition"] == "investigation_required"
    assert result["recipe_id"] is None
    assert "must not authorize recovery" in result["message"]
