"""Generic, language-independent CI/CD failure classification and reporting."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from cicd_recovery.classification.classifier import (
    GenericFailureClassifier,
    get_default_classifier,
)
from cicd_recovery.evidence.redaction import redact_text


def analyze_job(
    *,
    job: dict[str, Any],
    raw_log: str,
    classifier: GenericFailureClassifier | None = None,
    max_excerpt_chars: int = 3000,
) -> dict[str, Any]:
    """Classify one failed CI job using only the shared generic taxonomy.

    Classification is descriptive. It does not select a recovery procedure, grant
    execution permission, request approval, or authorize any repository mutation.
    """
    if isinstance(max_excerpt_chars, bool) or not isinstance(max_excerpt_chars, int) or max_excerpt_chars < 1:
        raise ValueError("max_excerpt_chars must be a positive integer")

    safe_log = redact_text(raw_log)
    active_classifier = classifier or get_default_classifier()
    classification = active_classifier.classify(safe_log, job=job).to_dict()

    steps = job.get("steps") or []
    failed_steps = [
        {
            "name": step.get("name", "(unnamed step)"),
            "conclusion": step.get("conclusion"),
            "number": step.get("number"),
        }
        for step in steps
        if isinstance(step, dict)
        and step.get("conclusion") in {"failure", "timed_out", "cancelled"}
    ]

    nonempty_lines = [line.strip() for line in safe_log.splitlines() if line.strip()]
    excerpt = "\n".join(nonempty_lines[-40:])[-max_excerpt_chars:]

    return {
        "job_id": job.get("id"),
        "job_name": job.get("name", "(unnamed job)"),
        "job_conclusion": job.get("conclusion"),
        "failed_steps": failed_steps,
        "classification": classification,
        "sanitized_log_excerpt": excerpt,
    }


def build_report(
    *,
    repository: str,
    run: dict[str, Any],
    jobs: list[dict[str, Any]],
    analyses: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a classification-only report with fail-closed recovery permissions."""
    investigation_required = bool(analyses)
    return {
        "schema_version": 3,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "generic_language_independent_failure_classification",
        "ai_investigation": "separate_read_only_workflow_job",
        "recovery_enabled": False,
        "repository": repository,
        "workflow_run": {
            "id": run.get("id"),
            "name": run.get("name"),
            "workflow_id": run.get("workflow_id"),
            "event": run.get("event"),
            "status": run.get("status"),
            "conclusion": run.get("conclusion"),
            "head_branch": run.get("head_branch"),
            "head_sha": run.get("head_sha"),
            "run_number": run.get("run_number"),
            "run_attempt": run.get("run_attempt", 1),
            "latest_run_attempt": run.get("latest_run_attempt", run.get("run_attempt", 1)),
            "html_url": run.get("html_url"),
        },
        "job_count": len(jobs),
        "failed_job_count": len(analyses),
        "analyses": analyses,
        "routing": {
            # Until Knowledge Manager and shared playbook resolution are implemented,
            # every failed job is eligible for read-only AI investigation.
            "failure_investigation_required": investigation_required,
            "human_approval_required": False,
            "remediation_allowed": False,
            "commit_allowed": False,
            "push_allowed": False,
            "ci_retry_allowed": False,
        },
        "limitations": [
            "This report classifies failures; it does not establish a confirmed root cause.",
            "No Knowledge Manager or shared recovery playbook resolver is connected yet.",
            "All failed jobs are routed to separate read-only AI investigation while recovery knowledge is unavailable.",
            "No remediation, validation command, approval request, workflow mutation, deployment, commit, push, or CI retry is performed.",
            "Technology-specific error signatures are normalized into shared language-independent signals.",
            "An unmatched failure is reported as unknown_failure rather than guessed.",
        ],
    }
