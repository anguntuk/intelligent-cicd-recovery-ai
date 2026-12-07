"""Normalize heterogeneous CI/CD log messages into technology-neutral signals."""
from __future__ import annotations

from typing import Any

from cicd_recovery.classification.models import NormalizedEvidence, NormalizedSignal
from cicd_recovery.classification.rule_loader import SignalDefinition


def normalize_failure_evidence(
    raw_log: str,
    signal_definitions: tuple[SignalDefinition, ...],
    *,
    job: dict[str, Any] | None = None,
    max_evidence_per_signal: int = 5,
    max_line_chars: int = 700,
) -> NormalizedEvidence:
    """Convert raw logs into shared signals while retaining sanitized supporting lines.

    Callers should redact secrets before invoking this function. The normalizer does not
    infer a programming language; language/runtime-specific error spellings map to shared
    signal identifiers such as ``resource.not_found``.
    """
    if not isinstance(raw_log, str):
        raise TypeError("raw_log must be a string")
    if (
        isinstance(max_evidence_per_signal, bool)
        or not isinstance(max_evidence_per_signal, int)
        or max_evidence_per_signal < 1
    ):
        raise ValueError("max_evidence_per_signal must be a positive integer")
    if (
        isinstance(max_line_chars, bool)
        or not isinstance(max_line_chars, int)
        or max_line_chars < 1
    ):
        raise ValueError("max_line_chars must be a positive integer")

    collected: list[NormalizedSignal] = []
    lines = raw_log.splitlines()
    for definition in signal_definitions:
        matched_lines: list[str] = []
        for line in lines:
            if any(pattern.search(line) for pattern in definition.patterns):
                cleaned = line.strip()
                if cleaned and cleaned not in matched_lines:
                    matched_lines.append(cleaned[:max_line_chars])
                if len(matched_lines) >= max_evidence_per_signal:
                    break
        if matched_lines:
            collected.append(NormalizedSignal(
                signal_id=definition.signal_id,
                strength=definition.strength,
                evidence=tuple(matched_lines),
            ))

    job_data = job or {}
    steps = job_data.get("steps") or []
    failed_steps = tuple(
        str(step.get("name", "(unnamed step)"))
        for step in steps
        if isinstance(step, dict)
        and step.get("conclusion") in {"failure", "timed_out", "cancelled"}
    )
    job_name = job_data.get("name")
    return NormalizedEvidence(
        signals=tuple(collected),
        job_name=str(job_name) if job_name is not None else None,
        failed_steps=failed_steps,
    )
