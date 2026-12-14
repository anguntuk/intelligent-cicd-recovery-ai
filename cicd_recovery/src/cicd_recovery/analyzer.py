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
    resolution_required = bool(analyses)
    return {
        "schema_version": 3,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "generic_language_independent_failure_classification",
        "ai_investigation": "conditional_read_only_fallback_after_recovery_resolution",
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
            # Classification is not a final route decision. The separate recovery
            # controller must check its exact recipe registry before AI is eligible.
            "recovery_resolution_required": resolution_required,
            "failure_investigation_required": False,
            "human_approval_required": False,
            "remediation_allowed": False,
            "commit_allowed": False,
            "push_allowed": False,
            "ci_retry_allowed": False,
        },
        "limitations": [
            "This report classifies failures; it does not establish a confirmed root cause or final route.",
            "A separate allowlisted local recovery recipe registry is checked after classification.",
            "Read-only AI investigation is eligible only when recovery resolution reports no applicable recipe.",
            "A matched recipe that fails validation stops fail-closed; it does not silently fall back to AI or approval.",
            "No remediation authorization, approval, workflow mutation, deployment, commit, push, or CI retry is granted by classification.",
            "Technology-specific error signatures are normalized into shared language-independent signals.",
            "An unmatched failure is reported as unknown_failure rather than guessed.",
        ],
    }
