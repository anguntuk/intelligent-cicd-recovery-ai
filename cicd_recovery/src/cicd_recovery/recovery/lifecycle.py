"""Bounded recovery candidate preparation and post-approval patch review.

The generic classifier remains descriptive and does not authorize recovery. This module
contains one separately allowlisted demonstration recipe for the known frontend title
mismatch. It creates a patch in an isolated checkout, validates it, and emits short-lived
approval evidence. It never commits, pushes, retries CI, writes a Knowledge Manager, or
creates persistent investigation checkpoints.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from cicd_recovery.evidence.redaction import redact_text

RECIPE_ID = "frontend_title_mismatch_v2"
OLD_TITLE = "CI/CD Recovery Demo"
NEW_TITLE = "CI/CD Recovery Dashboard"
FAILURE_MESSAGE = "Frontend title does not match the expected product title"
ALLOWED_FILES = (
    "frontend/src/index.html",
    "frontend/test/app.test.js",
    "frontend/test/known-issue-demo.test.js",
)
VALIDATIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("npm test", ("npm", "test")),
    ("npm run build", ("npm", "run", "build")),
)

_APP_TEST_OLD_ASSERTION = re.compile(
    r"(?P<prefix>assert\.match\(\s*page\s*,\s*/<title>)"
    r"CI\\/CD Recovery Demo"
    r"(?P<suffix><\\/title>/\s*\);)",
    re.MULTILINE,
)
_APP_TEST_NEW_ASSERTION = re.compile(
    r"assert\.match\(\s*page\s*,\s*/<title>CI\\/CD Recovery Dashboard<\\/title>/\s*\);",
    re.MULTILINE,
)
_KNOWN_ISSUE_STUB = re.compile(
    r"(?m)^(?P<indent>[ \t]*)const actualTitle = ['\"]CI/CD Recovery Demo['\"];[ \t]*\r?\n"
    r"[ \t]*const expectedTitle = ['\"]CI/CD Recovery Dashboard['\"];[ \t]*\r?\n"
    r"[ \t]*\r?\n"
    r"[ \t]*assert\.equal\([ \t]*\r?\n"
    r"[ \t]+actualTitle,[ \t]*\r?\n"
    r"[ \t]+expectedTitle,[ \t]*\r?\n"
    r"[ \t]+['\"]Frontend title does not match the expected product title['\"][ \t]*\r?\n"
    r"[ \t]*\);"
)
_KNOWN_ISSUE_LIVE_ASSERTION = re.compile(
    r"const actualTitle\s*=\s*page\.match\(/<title>\(\.\*\?\)<\\/title>/\)\?\.\[1\]"
)


class RecoveryNotApplicable(ValueError):
    """The report or repository does not match the one supported recovery recipe."""


class RecoveryValidationError(RuntimeError):
    """A supported candidate failed validation and must not reach approval."""


class RecoveryWorkspaceError(RecoveryValidationError):
    """The checked-out source workspace is not safe to use for recovery."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, value: dict[str, Any]) -> bytes:
    data = (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def _safe_file(root: Path, relative: str) -> Path:
    relative_path = Path(relative)
    if relative_path.is_absolute() or ".." in relative_path.parts:
        raise RecoveryNotApplicable(f"Unsafe repository-relative path: {relative}")
    candidate = root / relative_path
    current = root
    for part in relative_path.parts:
        current = current / part
        if current.is_symlink():
            raise RecoveryNotApplicable(f"Symlink path components are not supported: {relative}")
    resolved = candidate.resolve(strict=False)
    if not resolved.is_relative_to(root.resolve()):
        raise RecoveryNotApplicable(f"Path escapes project root: {relative}")
    if not candidate.is_file():
        raise RecoveryNotApplicable(f"Required recipe file is missing: {relative}")
    return candidate


def _read_utf8(path: Path, relative: str) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RecoveryNotApplicable(f"{relative} is not valid UTF-8") from exc


def _transform_html(source: str) -> tuple[str, str]:
    matches = list(re.finditer(r"<title>\s*(.*?)\s*</title>", source, re.IGNORECASE | re.DOTALL))
    if len(matches) != 1:
        raise RecoveryNotApplicable(
            f"frontend/src/index.html must contain exactly one title element; found {len(matches)}"
        )
    current = matches[0].group(1).strip()
    if current == NEW_TITLE:
        return source, "already_correct"
    if current != OLD_TITLE:
        raise RecoveryNotApplicable(
            f"Unsupported title {current!r}; expected {OLD_TITLE!r} or {NEW_TITLE!r}"
        )
    updated, count = re.subn(
        r"(<title>\s*)CI/CD Recovery Demo(\s*</title>)",
        rf"\g<1>{NEW_TITLE}\g<2>",
        source,
        count=1,
        flags=re.IGNORECASE,
    )
    if count != 1:
        raise RecoveryNotApplicable("Could not safely update the HTML title")
    return updated, "updated"


def _transform_app_test(source: str) -> tuple[str, str]:
    matches = list(_APP_TEST_OLD_ASSERTION.finditer(source))
    if len(matches) == 1:
        escaped = NEW_TITLE.replace("/", r"\/")
        updated = _APP_TEST_OLD_ASSERTION.sub(
            lambda match: f"{match.group('prefix')}{escaped}{match.group('suffix')}",
            source,
            count=1,
        )
        return updated, "updated"
    if len(matches) > 1:
        raise RecoveryNotApplicable("Multiple supported title assertions were found")
    if len(list(_APP_TEST_NEW_ASSERTION.finditer(source))) == 1:
        return source, "already_correct"
    raise RecoveryNotApplicable("app.test.js does not contain the supported title assertion")


def _transform_known_issue_test(source: str) -> tuple[str, str]:
    matches = list(_KNOWN_ISSUE_STUB.finditer(source))
    if len(matches) == 1:
        indent = matches[0].group("indent")
        newline = "\r\n" if "\r\n" in source else "\n"
        replacement = (
            f"{indent}const page = fs.readFileSync(\n"
            f"{indent}  path.join(__dirname, '..', 'src', 'index.html'),\n"
            f"{indent}  'utf8'\n"
            f"{indent});\n"
            f"{indent}const actualTitle = page.match(/<title>(.*?)<\\/title>/)?.[1] ?? null;\n"
            f"{indent}const expectedTitle = '{NEW_TITLE}';\n\n"
            f"{indent}assert.equal(\n"
            f"{indent}  actualTitle,\n"
            f"{indent}  expectedTitle,\n"
            f"{indent}  '{FAILURE_MESSAGE}'\n"
            f"{indent});"
        ).replace("\n", newline)
        updated = _KNOWN_ISSUE_STUB.sub(lambda _match: replacement, source, count=1)
        if "require('node:fs')" not in updated:
            anchor = "const assert = require('node:assert/strict');"
            if updated.count(anchor) != 1:
                raise RecoveryNotApplicable("Cannot safely add the fs import")
            updated = updated.replace(anchor, anchor + newline + "const fs = require('node:fs');", 1)
        if "require('node:path')" not in updated:
            anchor = "const fs = require('node:fs');"
            if updated.count(anchor) != 1:
                raise RecoveryNotApplicable("Cannot safely add the path import")
            updated = updated.replace(anchor, anchor + newline + "const path = require('node:path');", 1)
        return updated, "updated"
    if len(matches) > 1:
        raise RecoveryNotApplicable("Multiple hard-coded title assertions were found")
    if (
        _KNOWN_ISSUE_LIVE_ASSERTION.search(source)
        and f"const expectedTitle = '{NEW_TITLE}';" in source
        and FAILURE_MESSAGE in source
        and "require('node:fs')" in source
        and "require('node:path')" in source
        and "assert.equal(" in source
    ):
        return source, "already_correct"
    raise RecoveryNotApplicable("known-issue test does not match the supported title-mismatch recipe")


def _validate_diagnosis(
    diagnosis_path: Path,
    *,
    repository: str,
    source_run_id: str,
    source_sha: str,
    source_branch: str,
) -> dict[str, Any]:
    try:
        report = json.loads(diagnosis_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RecoveryNotApplicable(f"Cannot read generic classification report: {exc}") from exc
    if not isinstance(report, dict) or report.get("schema_version") != 3:
        raise RecoveryNotApplicable("Only schema-v3 generic classification reports are supported")
    routing = report.get("routing")
    non_authorizing_fields = (
        "human_approval_required",
        "remediation_allowed",
        "commit_allowed",
        "push_allowed",
        "ci_retry_allowed",
    )
    if not isinstance(routing, dict) or any(routing.get(field) is not False for field in non_authorizing_fields):
        raise RecoveryNotApplicable("Generic classification report must not authorize recovery or repository writes")
    run = report.get("workflow_run")
    if not isinstance(run, dict):
        raise RecoveryNotApplicable("Classification report has no workflow_run context")
    if report.get("repository") != repository:
        raise RecoveryNotApplicable("Classification report repository does not match the caller")
    if str(run.get("id", "")) != str(source_run_id):
        raise RecoveryNotApplicable("Classification report run ID does not match the failed run")
    if run.get("name") != "Frontend CI" or run.get("conclusion") != "failure":
        raise RecoveryNotApplicable("Only failed Frontend CI runs are eligible for this demo recipe")
    if run.get("head_sha") != source_sha or run.get("head_branch") != source_branch:
        raise RecoveryNotApplicable("Classification report source revision does not match the caller")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", source_sha):
        raise RecoveryNotApplicable("Source SHA must be a 40-character Git commit SHA")
    if not source_branch.startswith("feature/") or len(source_branch) <= len("feature/"):
        raise RecoveryNotApplicable("Recovery is restricted to feature/* branches")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise RecoveryNotApplicable("Repository must be in OWNER/REPO format")

    analyses = report.get("analyses")
    if not isinstance(analyses, list) or len(analyses) != 1:
        raise RecoveryNotApplicable("Recipe requires exactly one failed job analysis")
    analysis = analyses[0]
    classification = analysis.get("classification", {})
    if classification.get("status") != "classified":
        raise RecoveryNotApplicable("Unknown or unclassified failures are read-only")
    if classification.get("category") != "test_failure":
        raise RecoveryNotApplicable("Generic category is not test_failure")
    if "generic_test_failure" not in (classification.get("matched_rule_ids") or []):
        raise RecoveryNotApplicable("Generic test-failure rule did not match")
    signal_ids = {item.get("signal_id") for item in classification.get("signals", [])}
    if "test.execution_failed" not in signal_ids:
        raise RecoveryNotApplicable("Test execution failure signal is missing")
    failed_steps = {str(item.get("name", "")) for item in analysis.get("failed_steps", [])}
    if "Run tests" not in failed_steps:
        raise RecoveryNotApplicable("The failed step is not the known Frontend CI test step")

    excerpt = analysis.get("sanitized_log_excerpt")
    if not isinstance(excerpt, str) or not all(
        token in excerpt for token in (OLD_TITLE, NEW_TITLE, FAILURE_MESSAGE)
    ):
        raise RecoveryNotApplicable("Failure log does not match the exact known title-mismatch signature")
    return report


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", *args], cwd=root, text=True, capture_output=True, check=False, timeout=30
    )
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "git command failed").strip()
        raise RecoveryWorkspaceError(f"Git verification failed: {message[-2000:]}")
    return result


def _verify_checkout(root: Path, *, expected_sha: str, expected_branch: str | None = None) -> None:
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    if head != expected_sha:
        raise RecoveryWorkspaceError("Checked-out source commit does not match the failed CI SHA")
    if expected_branch:
        branch = _git(root, "branch", "--show-current").stdout.strip()
        # Detached checkouts are accepted only when the job explicitly checked out the source SHA.
        if branch and branch != expected_branch:
            raise RecoveryWorkspaceError("Checked-out branch does not match the failed source branch")
    status = _git(root, "status", "--porcelain").stdout.strip()
    if status:
        raise RecoveryWorkspaceError("Recovery workspace must start clean")


def _run_validations(root: Path) -> list[dict[str, Any]]:
    frontend = root / "frontend"
    results: list[dict[str, Any]] = []
    for label, command in VALIDATIONS:
        try:
            process = subprocess.run(
                list(command),
                cwd=frontend,
                text=True,
                capture_output=True,
                check=False,
                timeout=600,
                shell=False,
            )
            item: dict[str, Any] = {
                "command": label,
                "exit_code": process.returncode,
                "stdout": redact_text(process.stdout or "")[-20000:],
                "stderr": redact_text(process.stderr or "")[-20000:],
                "passed": process.returncode == 0,
            }
        except subprocess.TimeoutExpired as exc:
            item = {"command": label, "passed": False, "error": f"Timed out after {exc.timeout} seconds"}
        except OSError as exc:
            item = {"command": label, "passed": False, "error": str(exc)}
        results.append(item)
        if not item["passed"]:
            break
    return results


def _assert_only_allowlisted_changes(root: Path) -> None:
    """Reject validation side effects outside the recipe's explicit file allowlist."""
    status_lines = _git(root, "status", "--porcelain=v1", "--untracked-files=all").stdout.splitlines()
    changed_paths: set[str] = set()
    for line in status_lines:
        if len(line) < 4:
            raise RecoveryNotApplicable("Git reported an unparseable workspace change")
        path = line[3:]
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        changed_paths.add(path)
    unexpected = changed_paths - set(ALLOWED_FILES)
    if unexpected:
        raise RecoveryNotApplicable(
            "Recovery or validation modified files outside the recipe allowlist: "
            + ", ".join(sorted(unexpected))
        )


def _create_patch(root: Path) -> bytes:
    patch = _git(root, "diff", "--binary", "--", *ALLOWED_FILES).stdout.encode("utf-8")
    if not patch:
        raise RecoveryNotApplicable("The supported recipe produced no patch")
    changed = _git(root, "diff", "--name-only", "--", *ALLOWED_FILES).stdout.splitlines()
    if not changed or set(changed) - set(ALLOWED_FILES):
        raise RecoveryNotApplicable("Recipe attempted to modify files outside its allowlist")
    return patch


def _apply_transformations(root: Path) -> tuple[dict[str, bytes], dict[str, str]]:
    paths = {relative: _safe_file(root, relative) for relative in ALLOWED_FILES}
    originals = {relative: path.read_bytes() for relative, path in paths.items()}
    contents = {relative: _read_utf8(paths[relative], relative) for relative in ALLOWED_FILES}
    transformed = (
        _transform_html(contents[ALLOWED_FILES[0]]),
        _transform_app_test(contents[ALLOWED_FILES[1]]),
        _transform_known_issue_test(contents[ALLOWED_FILES[2]]),
    )
    updated = {relative: item[0].encode("utf-8") for relative, item in zip(ALLOWED_FILES, transformed, strict=True)}
    states = {relative: item[1] for relative, item in zip(ALLOWED_FILES, transformed, strict=True)}
    try:
        for relative, data in updated.items():
            if originals[relative] != data:
                (root / relative).write_bytes(data)
    except OSError:
        for relative, content in originals.items():
            (root / relative).write_bytes(content)
        raise
    return originals, states


def _restore_original_files(root: Path, originals: dict[str, bytes]) -> None:
    for relative, content in originals.items():
        target = root / relative
        if target.is_file() and not target.is_symlink():
            target.write_bytes(content)


def _assert_final_semantics(root: Path) -> None:
    html = _read_utf8(_safe_file(root, ALLOWED_FILES[0]), ALLOWED_FILES[0])
    app_test = _read_utf8(_safe_file(root, ALLOWED_FILES[1]), ALLOWED_FILES[1])
    known_test = _read_utf8(_safe_file(root, ALLOWED_FILES[2]), ALLOWED_FILES[2])
    titles = re.findall(r"<title>\s*(.*?)\s*</title>", html, re.IGNORECASE | re.DOTALL)
    if titles != [NEW_TITLE]:
        raise RecoveryNotApplicable("Final HTML title is not the expected product title")
    if len(list(_APP_TEST_NEW_ASSERTION.finditer(app_test))) != 1:
        raise RecoveryNotApplicable("Application test no longer asserts the expected HTML title")
    if ".skip" in known_test or ".only" in known_test or "assert.equal(" not in known_test:
        raise RecoveryNotApplicable("Known-issue test was skipped, focused, or weakened")
    if not _KNOWN_ISSUE_LIVE_ASSERTION.search(known_test):
        raise RecoveryNotApplicable("Known-issue test does not read the actual HTML title")
    if f"const expectedTitle = '{NEW_TITLE}';" not in known_test or FAILURE_MESSAGE not in known_test:
        raise RecoveryNotApplicable("Known-issue test does not retain its expected value and assertion message")


def _validate_context(
    context_path: Path,
    artifact_dir: Path,
    *,
    repository: str,
    source_run_id: str,
    source_sha: str,
    source_branch: str,
    require_review: bool,
) -> tuple[dict[str, Any], bytes, bytes]:
    patch_path = artifact_dir / "patch.diff"
    validation_path = artifact_dir / "validation-report.json"
    if artifact_dir.is_symlink() or any(
        path.is_symlink() or not path.is_file() for path in (context_path, patch_path, validation_path)
    ):
        raise RecoveryNotApplicable("Approval artifact contains a missing or symlinked evidence file")
    try:
        context = json.loads(context_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RecoveryNotApplicable(f"Cannot read approval-context.json: {exc}") from exc
    if context.get("schema_version") != 1:
        raise RecoveryNotApplicable("Unsupported approval-context schema version")
    expected_source = {
        "repository": repository,
        "run_id": str(source_run_id),
        "sha": source_sha,
        "branch": source_branch,
    }
    source = context.get("source")
    if not isinstance(source, dict) or {key: str(source.get(key, "")) for key in expected_source} != expected_source:
        raise RecoveryNotApplicable("Approval context source identity does not match this workflow run")
    if context.get("candidate", {}).get("recipe_id") != RECIPE_ID:
        raise RecoveryNotApplicable("Approval context does not identify the allowlisted recipe")
    patch = patch_path.read_bytes()
    validation = validation_path.read_bytes()
    if sha256_bytes(patch) != context.get("patch", {}).get("sha256"):
        raise RecoveryNotApplicable("Patch artifact SHA-256 does not match approval context")
    if sha256_bytes(validation) != context.get("validation", {}).get("report_sha256"):
        raise RecoveryNotApplicable("Validation report SHA-256 does not match approval context")
    validation_json = json.loads(validation.decode("utf-8"))
    if validation_json.get("status") != "passed" or context.get("validation", {}).get("status") != "passed":
        raise RecoveryNotApplicable("Build/test validation evidence is not successful")
    expected_identity = {
        "repository": repository,
        "run_id": str(source_run_id),
        "sha": source_sha,
        "branch": source_branch,
    }
    validation_source = validation_json.get("source", {})
    if {key: str(validation_source.get(key, "")) for key in expected_identity} != expected_identity:
        raise RecoveryNotApplicable("Validation report source identity does not match approval context")
    if validation_json.get("recipe_id") != RECIPE_ID:
        raise RecoveryNotApplicable("Validation report does not identify the allowlisted recipe")
    validation_changed = validation_json.get("changed_files")
    if (
        not isinstance(validation_changed, list)
        or not validation_changed
        or any(path not in ALLOWED_FILES for path in validation_changed)
    ):
        raise RecoveryNotApplicable("Validation report contains an empty or non-allowlisted changed-file set")
    validation_steps = validation_json.get("validation")
    if not isinstance(validation_steps, list) or [item.get("command") for item in validation_steps] != [label for label, _ in VALIDATIONS]:
        raise RecoveryNotApplicable("Validation report does not contain the required validation commands in order")
    if not all(item.get("passed") is True for item in validation_steps):
        raise RecoveryNotApplicable("Validation report contains a failed validation command")
    if require_review:
        review_path = artifact_dir / "review-report.json"
        if review_path.is_symlink() or not review_path.is_file():
            raise RecoveryNotApplicable("Reviewed approval artifact is missing or symlinked review-report.json")
        review = review_path.read_bytes()
        review_json = json.loads(review.decode("utf-8"))
        if sha256_bytes(review) != context.get("review", {}).get("report_sha256"):
            raise RecoveryNotApplicable("Review report SHA-256 does not match approval context")
        if context.get("review", {}).get("status") != "approved" or review_json.get("status") != "approved":
            raise RecoveryNotApplicable("Patch review evidence is not approved")
        if review_json.get("source") != source or review_json.get("candidate") != context.get("candidate"):
            raise RecoveryNotApplicable("Review report source/candidate does not match approval context")
        if review_json.get("patch_sha256") != context.get("patch", {}).get("sha256"):
            raise RecoveryNotApplicable("Review report patch hash does not match approval context")
        review_changed = review_json.get("changed_files")
        if (
            not isinstance(review_changed, list)
            or not review_changed
            or any(path not in ALLOWED_FILES for path in review_changed)
            or len(review_changed) != len(set(review_changed))
            or set(review_changed) != set(validation_changed)
        ):
            raise RecoveryNotApplicable("Review report changed-file set does not match the validated allowlisted patch")
        review_validation = review_json.get("validation")
        if not isinstance(review_validation, list) or [item.get("command") for item in review_validation] != [label for label, _ in VALIDATIONS]:
            raise RecoveryNotApplicable("Review report does not contain the required validation commands in order")
        if not all(item.get("passed") is True for item in review_validation):
            raise RecoveryNotApplicable("Review report contains a failed validation command")
        checks = review_json.get("policy_checks", {})
        required_checks = {
            "allowlisted_paths_only",
            "source_sha_matches",
            "patch_sha256_matches",
            "assertions_preserved",
            "tests_not_skipped_or_focused",
            "post_approval_validation_passed",
        }
        if not isinstance(checks, dict) or any(checks.get(item) is not True for item in required_checks):
            raise RecoveryNotApplicable("Review report is missing a required successful policy check")
    return context, patch, validation


def prepare_recovery_candidate(
    project_root: Path,
    diagnosis_path: Path,
    output_dir: Path,
    *,
    repository: str,
    source_run_id: str,
    source_sha: str,
    source_branch: str,
    validation_runner: Callable[[Path], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Prepare and validate the one supported recipe without committing or requesting approval."""
    root = project_root.resolve()
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    result_path = output_dir / "recovery-preparation.json"
    originals: dict[str, bytes] = {}
    try:
        report = _validate_diagnosis(
            diagnosis_path,
            repository=repository,
            source_run_id=str(source_run_id),
            source_sha=source_sha,
            source_branch=source_branch,
        )
        _verify_checkout(root, expected_sha=source_sha)
        has_platform_manifest = (root / "pyproject.toml").is_file() or (
            root / "cicd_recovery" / "pyproject.toml"
        ).is_file()
        if not has_platform_manifest or not (root / "frontend/package.json").is_file():
            raise RecoveryNotApplicable("Project root does not contain the supported Python/frontend layout")
        try:
            package = json.loads((root / "frontend/package.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RecoveryNotApplicable(f"Cannot read frontend/package.json: {exc}") from exc
        scripts = package.get("scripts", {})
        if not isinstance(scripts, dict) or not all(scripts.get(name) for name in ("test", "build")):
            raise RecoveryNotApplicable("Frontend package must define test and build scripts")
        originals, states = _apply_transformations(root)
        _assert_final_semantics(root)
        _assert_only_allowlisted_changes(root)
        candidate_patch = _create_patch(root)
        runner = validation_runner or _run_validations
        validation_results = runner(root)
        if len(validation_results) != len(VALIDATIONS) or not all(item.get("passed") is True for item in validation_results):
            _restore_original_files(root, originals)
            report_obj = {
                "schema_version": 1,
                "status": "validation_failed_rolled_back",
                "eligible": False,
                "recipe_id": RECIPE_ID,
                "source": {"repository": repository, "run_id": str(source_run_id), "sha": source_sha, "branch": source_branch},
                "validation": validation_results,
                "rollback_performed": True,
                "commit_performed": False,
                "push_performed": False,
                "ci_retry_triggered": False,
            }
            _write_json(result_path, report_obj)
            raise RecoveryValidationError("Candidate failed validation; changes were rolled back")

        _assert_final_semantics(root)
        _assert_only_allowlisted_changes(root)
        patch = _create_patch(root)
        if patch != candidate_patch:
            _restore_original_files(root, originals)
            report_obj = {
                "schema_version": 1,
                "status": "validation_failed_rolled_back",
                "eligible": False,
                "recipe_id": RECIPE_ID,
                "source": {"repository": repository, "run_id": str(source_run_id), "sha": source_sha, "branch": source_branch},
                "validation": validation_results,
                "rollback_performed": True,
                "commit_performed": False,
                "push_performed": False,
                "ci_retry_triggered": False,
                "message": "Validation commands changed the candidate patch after it was prepared.",
            }
            _write_json(result_path, report_obj)
            raise RecoveryValidationError("Validation commands mutated the recovery patch; changes were rolled back")
        candidate_id = f"frontend-title-mismatch-{source_run_id}-{source_sha[:12]}"
        artifact_dir = output_dir / "artifact"
        artifact_dir.mkdir(parents=True, exist_ok=True)
        (artifact_dir / "patch.diff").write_bytes(patch)
        validation_report = {
            "schema_version": 1,
            "status": "passed",
            "recipe_id": RECIPE_ID,
            "source": {"repository": repository, "run_id": str(source_run_id), "sha": source_sha, "branch": source_branch},
            "candidate": {"id": candidate_id, "recipe_id": RECIPE_ID},
            "changed_files": _git(root, "diff", "--name-only", "--", *ALLOWED_FILES).stdout.splitlines(),
            "transformation_states": states,
            "validation": validation_results,
            "created_at": _now(),
        }
        validation_bytes = _write_json(artifact_dir / "validation-report.json", validation_report)
        context = {
            "schema_version": 1,
            "source": {"repository": repository, "run_id": str(source_run_id), "sha": source_sha, "branch": source_branch},
            "candidate": {"id": candidate_id, "recipe_id": RECIPE_ID},
            "patch": {"file": "patch.diff", "sha256": sha256_bytes(patch)},
            "validation": {"status": "passed", "report_file": "validation-report.json", "report_sha256": sha256_bytes(validation_bytes)},
        }
        _write_json(artifact_dir / "approval-context.json", context)
        (artifact_dir / "diagnosis-report.json").write_bytes(diagnosis_path.read_bytes())
        result = {
            "schema_version": 1,
            "status": "validated_pending_remediation_approval",
            "disposition": "recoverable",
            "eligible": True,
            "recipe_id": RECIPE_ID,
            "candidate_id": candidate_id,
            "artifact_directory": str(artifact_dir),
            "artifact_files": ["approval-context.json", "patch.diff", "validation-report.json", "diagnosis-report.json"],
            "patch_sha256": sha256_bytes(patch),
            "source": context["source"],
            "commit_performed": False,
            "push_performed": False,
            "ci_retry_triggered": False,
        }
        _write_json(result_path, result)
        return result
    except RecoveryWorkspaceError as exc:
        _restore_original_files(root, originals)
        report_obj = {
            "schema_version": 1,
            "status": "blocked_workspace_precondition",
            "disposition": "blocked",
            "eligible": False,
            "recipe_id": RECIPE_ID,
            "message": str(exc),
            "commit_performed": False,
            "push_performed": False,
            "ci_retry_triggered": False,
        }
        _write_json(result_path, report_obj)
        return report_obj
    except RecoveryValidationError:
        raise
    except RecoveryNotApplicable as exc:
        _restore_original_files(root, originals)
        result = {
            "schema_version": 1,
            "status": "not_applicable_read_only",
            "disposition": "investigation_required",
            "eligible": False,
            "recipe_id": None,
            "message": str(exc),
            "commit_performed": False,
            "push_performed": False,
            "ci_retry_triggered": False,
        }
        _write_json(result_path, result)
        return result


def review_recovery_candidate(
    project_root: Path,
    validated_artifact_dir: Path,
    output_dir: Path,
    *,
    repository: str,
    source_run_id: str,
    source_sha: str,
    source_branch: str,
    validation_runner: Callable[[Path], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Re-apply the validated patch after first approval, revalidate, and create review evidence."""
    root = project_root.resolve()
    validated_artifact_dir = validated_artifact_dir.resolve()
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    context, patch, _validation = _validate_context(
        validated_artifact_dir / "approval-context.json",
        validated_artifact_dir,
        repository=repository,
        source_run_id=str(source_run_id),
        source_sha=source_sha,
        source_branch=source_branch,
        require_review=False,
    )
    _verify_checkout(root, expected_sha=source_sha)
    patch_file = validated_artifact_dir / "patch.diff"
    check = subprocess.run(["git", "apply", "--check", str(patch_file)], cwd=root, text=True, capture_output=True, check=False, timeout=30)
    if check.returncode != 0:
        raise RecoveryNotApplicable(f"Validated patch cannot be applied cleanly: {check.stderr[-2000:]}")
    apply = subprocess.run(["git", "apply", str(patch_file)], cwd=root, text=True, capture_output=True, check=False, timeout=30)
    if apply.returncode != 0:
        raise RecoveryNotApplicable(f"Unable to apply validated patch: {apply.stderr[-2000:]}")
    changed = _git(root, "diff", "--name-only").stdout.splitlines()
    if not changed or set(changed) - set(ALLOWED_FILES):
        raise RecoveryNotApplicable("Reviewed patch changes files outside the recipe allowlist")
    actual_patch = _git(root, "diff", "--binary", "--", *ALLOWED_FILES).stdout.encode("utf-8")
    if sha256_bytes(actual_patch) != sha256_bytes(patch):
        raise RecoveryNotApplicable("Applied patch bytes do not match the approved candidate patch")
    _assert_final_semantics(root)
    runner = validation_runner or _run_validations
    validation_results = runner(root)
    if len(validation_results) != len(VALIDATIONS) or not all(item.get("passed") is True for item in validation_results):
        raise RecoveryValidationError("Post-approval recovery execution validation failed")
    _assert_final_semantics(root)
    _assert_only_allowlisted_changes(root)
    post_validation_patch = _git(root, "diff", "--binary", "--", *ALLOWED_FILES).stdout.encode("utf-8")
    if sha256_bytes(post_validation_patch) != sha256_bytes(patch):
        raise RecoveryValidationError("Post-approval validation mutated the reviewed patch")

    reviewed_dir = output_dir / "reviewed-artifact"
    reviewed_dir.mkdir(parents=True, exist_ok=True)
    (reviewed_dir / "patch.diff").write_bytes(patch)
    validation_bytes = (validated_artifact_dir / "validation-report.json").read_bytes()
    (reviewed_dir / "validation-report.json").write_bytes(validation_bytes)
    review_report = {
        "schema_version": 1,
        "status": "approved",
        "recipe_id": RECIPE_ID,
        "source": context["source"],
        "candidate": context["candidate"],
        "patch_sha256": sha256_bytes(patch),
        "changed_files": changed,
        "policy_checks": {
            "allowlisted_paths_only": True,
            "source_sha_matches": True,
            "patch_sha256_matches": True,
            "assertions_preserved": True,
            "tests_not_skipped_or_focused": True,
            "post_approval_validation_passed": True,
        },
        "validation": validation_results,
        "reviewed_at": _now(),
    }
    review_bytes = _write_json(reviewed_dir / "review-report.json", review_report)
    reviewed_context = dict(context)
    reviewed_context["review"] = {
        "status": "approved",
        "report_file": "review-report.json",
        "report_sha256": sha256_bytes(review_bytes),
    }
    _write_json(reviewed_dir / "approval-context.json", reviewed_context)
    (reviewed_dir / "diagnosis-report.json").write_bytes((validated_artifact_dir / "diagnosis-report.json").read_bytes())
    result = {
        "schema_version": 1,
        "status": "patch_review_approved_pending_commit_approval",
        "eligible": True,
        "candidate_id": context["candidate"]["id"],
        "artifact_directory": str(reviewed_dir),
        "patch_sha256": sha256_bytes(patch),
        "source": context["source"],
        "commit_performed": False,
        "push_performed": False,
        "ci_retry_triggered": False,
    }
    _write_json(output_dir / "recovery-review.json", result)
    return result
