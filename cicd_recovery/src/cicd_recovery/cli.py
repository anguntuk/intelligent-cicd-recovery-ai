"""CLI for generic, language-independent CI/CD failure classification."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from cicd_recovery.analyzer import analyze_job, build_report
from cicd_recovery.classification.classifier import (
    GenericFailureClassifier,
    get_default_classifier,
)
from cicd_recovery.classification.rule_loader import load_generic_rules
from cicd_recovery.integrations.github.github_api import GitHubActionsClient, GitHubApiError
from cicd_recovery.recovery.lifecycle import (
    RecoveryNotApplicable,
    RecoveryValidationError,
    prepare_recovery_candidate,
    review_recovery_candidate,
)


def find_project_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        if (
            (candidate / "pyproject.toml").is_file()
            and (candidate / "config" / "generic-classification-rules.yaml").is_file()
        ):
            return candidate
    return current


PROJECT_ROOT = find_project_root()
DEFAULT_FIXTURES = PROJECT_ROOT / "fixtures" / "logs"


def _safe_filename(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)


def _write_json(report: dict[str, Any], output_dir: Path, filename: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / filename
    output_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return output_path


def _build_classifier(generic_rules: Path | None) -> GenericFailureClassifier:
    if generic_rules is None:
        return get_default_classifier()
    return GenericFailureClassifier(load_generic_rules(generic_rules))


def _print_report_summary(report: dict[str, Any]) -> None:
    run = report.get("workflow_run", {})
    print("\n=== Intelligent CI/CD Recovery: Generic Failure Classification ===")
    print(f"Repository : {report.get('repository', 'local fixture')}")
    if run:
        print(
            f"Run ID     : {run.get('id')}\n"
            f"Workflow   : {run.get('name')}\n"
            f"Conclusion : {run.get('conclusion')}"
        )
    print("Recovery authorization: none (generic classification does not authorize a fix)")
    analyses = report.get("analyses", [])
    if not analyses:
        print("\nNo failed jobs were found to classify.")
    for analysis in analyses:
        classification = analysis.get("classification", {})
        print("\n----------------------------------------")
        print(f"Job        : {analysis.get('job_name')} (ID: {analysis.get('job_id')})")
        print(f"Conclusion : {analysis.get('job_conclusion')}")
        step_names = ", ".join(
            step.get("name", "(unnamed)") for step in analysis.get("failed_steps", [])
        )
        print(f"Failed step: {step_names or 'not reported'}")
        print(f"Category   : {classification.get('category', 'unknown_failure')}")
        print(f"Title      : {classification.get('title', 'Unclassified failure')}")
        print(f"Status     : {classification.get('status', 'unknown')}")
        print(f"Confidence : {classification.get('confidence', 'unknown')}")
        print(
            "Matched rules: "
            + (", ".join(classification.get("matched_rule_ids", [])) or "none")
        )
        signal_ids = [signal.get("signal_id") for signal in classification.get("signals", [])]
        print("Signals    : " + (", ".join(signal_ids) or "none"))
        print("Route      : pending recovery recipe resolution")
        print("AI fallback: only when no applicable trusted recipe is found")
        print("Approval   : not requested by classification")


def _append_github_step_summary(report: dict[str, Any]) -> None:
    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    run = report.get("workflow_run", {})
    lines = [
        "## Intelligent CI/CD Failure Classification",
        "",
        f"- **Repository:** {report.get('repository', 'unknown')}",
        f"- **Workflow:** {run.get('name', 'unknown')}",
        f"- **Run:** [{run.get('id', 'unknown')}]({run.get('html_url', '')})",
        f"- **Conclusion:** {run.get('conclusion', 'unknown')}",
        "- **Classification:** language-independent generic taxonomy",
        "- **Recovery resolution:** required before final route selection",
        "- **AI investigation:** conditional read-only fallback when no applicable recipe is found",
        "- **Human approval:** not requested by classification",
        "",
    ]
    for analysis in report.get("analyses", []):
        result = analysis.get("classification", {})
        failed_steps = ", ".join(
            step.get("name", "(unnamed)") for step in analysis.get("failed_steps", [])
        ) or "not reported"
        signals = ", ".join(
            item.get("signal_id", "") for item in result.get("signals", [])
        ) or "none"
        lines.extend([
            f"### {analysis.get('job_name', 'Unknown job')}",
            "",
            f"- **Failed step(s):** {failed_steps}",
            f"- **Category:** `{result.get('category', 'unknown_failure')}`",
            f"- **Classification status:** `{result.get('status', 'unknown')}`",
            f"- **Confidence:** `{result.get('confidence', 'unknown')}`",
            f"- **Matched generic rules:** {', '.join(result.get('matched_rule_ids', [])) or 'none'}",
            f"- **Normalized signals:** {signals}",
            "- **Next route:** resolve an exact allowlisted recovery recipe first; use read-only AI only when no applicable recipe is found.",
            "",
            "#### Sanitized log excerpt",
            "",
        ])
        excerpt = analysis.get("sanitized_log_excerpt", "")
        if excerpt:
            lines.extend(f"> `{line.replace('`', chr(39))}`" for line in excerpt.splitlines())
        else:
            lines.append("> No sanitized log excerpt was available.")
        lines.append("")
    with open(summary_path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def command_diagnose_fixture(args: argparse.Namespace) -> int:
    log_path = Path(args.file)
    if not log_path.is_file():
        print(f"Fixture file not found: {log_path}", file=sys.stderr)
        return 2
    try:
        classifier = _build_classifier(args.generic_rules)
        analysis = analyze_job(
            job={
                "id": None,
                "name": "Local fixture",
                "conclusion": "failure",
                "steps": [{"name": log_path.stem, "conclusion": "failure"}],
            },
            raw_log=log_path.read_text(encoding="utf-8", errors="replace"),
            classifier=classifier,
        )
    except (OSError, ValueError) as exc:
        print(f"Classification configuration/input error: {exc}", file=sys.stderr)
        return 2

    report = {
        "schema_version": 3,
        "mode": "local_generic_failure_classification",
        "recovery_enabled": False,
        "fixture": log_path.name,
        "analyses": [analysis],
        "routing": {
            "recovery_resolution_required": True,
            "failure_investigation_required": False,
            "human_approval_required": False,
            "remediation_allowed": False,
            "commit_allowed": False,
            "push_allowed": False,
            "ci_retry_allowed": False,
        },
    }
    _print_report_summary(report)
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(f"\nReport written to: {output_path}")
    else:
        print("\nJSON report:\n" + json.dumps(report, indent=2, ensure_ascii=False))
    print("\nRecovery recipe resolution is still required; no AI investigation or remediation was started by classification.")
    return 0


def command_list_runs(args: argparse.Namespace) -> int:
    token = os.getenv("GH_TOKEN", "")
    if not token:
        print("GH_TOKEN is not set. Use a fine-grained token with Actions: read.", file=sys.stderr)
        return 2
    try:
        with GitHubActionsClient(
            token,
            api_version=os.getenv("GITHUB_API_VERSION", "2026-03-10"),
        ) as client:
            runs = client.list_runs(args.repo, args.limit)
    except (GitHubApiError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(f"Recent workflow runs for {args.repo}:")
    for run in runs:
        print(
            f"- run_id={run.get('id')} attempt={run.get('run_attempt')} "
            f"status={run.get('status')} conclusion={run.get('conclusion')} "
            f"workflow={run.get('name')} url={run.get('html_url')}"
        )
    if not runs:
        print("No workflow runs found.")
    return 0


def _validate_target_run(
    run: dict[str, Any],
    *,
    require_feature_branch: bool,
    require_failure: bool,
    expected_workflow_name: str | None = None,
) -> None:
    if expected_workflow_name and run.get("name") != expected_workflow_name:
        raise ValueError(
            f"Refusing to analyze this run: expected workflow {expected_workflow_name!r}, "
            f"received {run.get('name')!r}."
        )
    if require_feature_branch:
        branch = run.get("head_branch")
        if not isinstance(branch, str) or not branch.startswith("feature/") or len(branch) <= 8:
            raise ValueError(
                f"Refusing to analyze this run: source branch must match feature/*; received {branch!r}."
            )
    if require_failure and run.get("conclusion") != "failure":
        raise ValueError(
            "Refusing to analyze this run: source workflow must have conclusion 'failure'; "
            f"received {run.get('conclusion')!r}."
        )


def command_diagnose_github(args: argparse.Namespace) -> int:
    token = os.getenv("GH_TOKEN", "")
    if not token:
        print("GH_TOKEN is not set. Use a fine-grained token with Actions: read.", file=sys.stderr)
        return 2
    try:
        classifier = _build_classifier(args.generic_rules)
        with GitHubActionsClient(
            token,
            api_version=os.getenv("GITHUB_API_VERSION", "2026-03-10"),
        ) as client:
            run = client.get_run(args.repo, args.run_id)
            latest_attempt = int(run.get("run_attempt", 1))
            run_attempt = args.run_attempt if args.run_attempt is not None else latest_attempt
            if not 1 <= run_attempt <= latest_attempt:
                raise ValueError(f"Requested run attempt must be between 1 and {latest_attempt}.")
            _validate_target_run(
                run,
                require_feature_branch=args.require_feature_branch,
                require_failure=args.require_failure and run_attempt == latest_attempt,
                expected_workflow_name=args.expected_workflow_name,
            )
            jobs = client.list_jobs(args.repo, args.run_id, run_attempt=run_attempt)
            failed_jobs = [
                job for job in jobs
                if job.get("conclusion") in {"failure", "timed_out", "cancelled"}
            ]
            if args.require_failure and not failed_jobs:
                raise ValueError(
                    f"Refusing to analyze attempt {run_attempt}: no failed jobs were returned."
                )
            analyses: list[dict[str, Any]] = []
            for job in failed_jobs:
                job_id = job.get("id")
                if not isinstance(job_id, int):
                    continue
                failed_steps = [
                    step for step in (job.get("steps") or [])
                    if step.get("conclusion") in {"failure", "timed_out"}
                    and isinstance(step.get("number"), int)
                ]
                step_logs: list[str] = []
                step_log_error: str | None = None
                for step in failed_steps:
                    try:
                        text = client.download_step_log(
                            args.repo,
                            job_id,
                            step["number"],
                            max_bytes=args.max_log_bytes,
                        )
                        step_logs.append(
                            f"===== FAILED STEP {step['number']}: "
                            f"{step.get('name', 'unnamed')} =====\n{text}"
                        )
                    except GitHubApiError as exc:
                        step_log_error = str(exc)
                        break
                if failed_steps and step_logs and step_log_error is None:
                    log_text, scope = "\n".join(step_logs), "failed_step_logs"
                else:
                    if step_log_error:
                        print(
                            "Warning: step log retrieval failed; using job log. "
                            f"{step_log_error}",
                            file=sys.stderr,
                        )
                    log_text = client.download_job_log(
                        args.repo,
                        job_id,
                        max_bytes=args.max_log_bytes,
                    )
                    scope = "full_job_log_fallback" if failed_steps else "full_job_log"
                analysis = analyze_job(job=job, raw_log=log_text, classifier=classifier)
                analysis["log_scope"] = scope
                analyses.append(analysis)
    except (GitHubApiError, OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    report_run = dict(run)
    report_run["latest_run_attempt"] = latest_attempt
    report_run["run_attempt"] = run_attempt
    report = build_report(repository=args.repo, run=report_run, jobs=jobs, analyses=analyses)
    _print_report_summary(report)
    filename = f"{_safe_filename(args.repo)}-run-{args.run_id}-attempt-{run_attempt}.json"
    output_path = _write_json(report, Path(args.output_dir), filename)
    _append_github_step_summary(report)
    print(f"\nGeneric classification report written to: {output_path}")
    print("No validation, approval request, remediation, retry, commit, or push was executed.")
    return 0



def command_prepare_recovery(args: argparse.Namespace) -> int:
    """Resolve the exact known recipe, create an isolated patch, and validate it."""
    try:
        result = prepare_recovery_candidate(
            args.project_root,
            args.diagnosis_report,
            args.output_dir,
            repository=args.repo,
            source_run_id=str(args.source_run_id),
            source_sha=args.source_sha,
            source_branch=args.source_branch,
        )
    except RecoveryValidationError as exc:
        print(f"Recovery candidate validation failed: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, RecoveryNotApplicable) as exc:
        print(f"Recovery candidate preparation failed: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result.get("eligible") is True:
        print("\nCandidate validated in an isolated workspace; no approval or repository write was performed.")
    elif result.get("disposition") == "blocked":
        print(
            f"\nRecovery resolution blocked by workspace precondition: "
            f"{result.get('message', 'workspace is not safe')}",
            file=sys.stderr,
        )
        print("AI fallback is not authorized for a workspace/precondition failure.", file=sys.stderr)
        return 2
    else:
        print(f"\nNo supported recovery candidate: {result.get('message', 'not applicable')}")
        print("The failure remains on the read-only investigation path.")
    return 0


def command_review_recovery(args: argparse.Namespace) -> int:
    """Reapply a validated candidate after first approval and produce review evidence."""
    try:
        result = review_recovery_candidate(
            args.project_root,
            args.validated_artifact_dir,
            args.output_dir,
            repository=args.repo,
            source_run_id=str(args.source_run_id),
            source_sha=args.source_sha,
            source_branch=args.source_branch,
        )
    except (OSError, ValueError, RecoveryNotApplicable, RecoveryValidationError) as exc:
        print(f"Recovery patch review failed closed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print("\nPatch review passed; commit/push remain blocked pending the second approval.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cicd-recovery",
        description="Language-independent CI/CD failure classification.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser("list-runs", help="List recent GitHub Actions runs")
    list_parser.add_argument("--repo", required=True)
    list_parser.add_argument("--limit", type=int, default=10)
    list_parser.set_defaults(func=command_list_runs)

    diagnose = subparsers.add_parser(
        "diagnose",
        help="Classify failed jobs in a GitHub Actions run",
    )
    diagnose.add_argument("--repo", required=True)
    diagnose.add_argument("--run-id", required=True, type=int)
    diagnose.add_argument("--run-attempt", type=int)
    diagnose.add_argument("--expected-workflow-name")
    diagnose.add_argument("--generic-rules", type=Path)
    diagnose.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "reports")
    diagnose.add_argument("--max-log-bytes", type=int, default=5_000_000)
    diagnose.add_argument("--require-feature-branch", action="store_true")
    diagnose.add_argument("--require-failure", action="store_true")
    diagnose.set_defaults(func=command_diagnose_github)


    prepare = subparsers.add_parser(
        "prepare-recovery",
        help="Prepare and validate the one allowlisted frontend title-mismatch candidate",
    )
    prepare.add_argument("--project-root", required=True, type=Path)
    prepare.add_argument("--diagnosis-report", required=True, type=Path)
    prepare.add_argument("--output-dir", required=True, type=Path)
    prepare.add_argument("--repo", required=True)
    prepare.add_argument("--source-run-id", required=True)
    prepare.add_argument("--source-sha", required=True)
    prepare.add_argument("--source-branch", required=True)
    prepare.set_defaults(func=command_prepare_recovery)

    review = subparsers.add_parser(
        "review-recovery",
        help="Reapply and review a validated candidate after remediation approval",
    )
    review.add_argument("--project-root", required=True, type=Path)
    review.add_argument("--validated-artifact-dir", required=True, type=Path)
    review.add_argument("--output-dir", required=True, type=Path)
    review.add_argument("--repo", required=True)
    review.add_argument("--source-run-id", required=True)
    review.add_argument("--source-sha", required=True)
    review.add_argument("--source-branch", required=True)
    review.set_defaults(func=command_review_recovery)

    fixture = subparsers.add_parser(
        "diagnose-fixture",
        help="Classify a local CI/CD log fixture",
    )
    fixture.add_argument("--file", required=True, type=Path)
    fixture.add_argument("--generic-rules", type=Path)
    fixture.add_argument("--output", type=Path)
    fixture.set_defaults(func=command_diagnose_fixture)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
