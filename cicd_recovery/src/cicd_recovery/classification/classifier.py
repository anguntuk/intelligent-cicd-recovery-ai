"""Generic failure classifier shared across programming languages and frameworks."""
from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path
from typing import Any

from cicd_recovery.classification.models import ClassificationResult, FailureCategory
from cicd_recovery.classification.normalizer import normalize_failure_evidence
from cicd_recovery.classification.rule_loader import GenericRuleSet, load_generic_rules


class GenericFailureClassifier:
    """Classify normalized failure signals without selecting or authorizing remediation."""

    def __init__(self, rule_set: GenericRuleSet) -> None:
        self.rule_set = rule_set

    def classify(self, raw_log: str, *, job: dict[str, Any] | None = None) -> ClassificationResult:
        normalized = normalize_failure_evidence(raw_log, self.rule_set.signals, job=job)
        signal_ids = normalized.signal_ids
        matched_rules = []
        for rule in self.rule_set.rules:
            any_match = not rule.any_signals or bool(signal_ids.intersection(rule.any_signals))
            all_match = set(rule.all_signals).issubset(signal_ids)
            if any_match and all_match:
                matched_rules.append(rule)

        if not matched_rules:
            return ClassificationResult(
                schema_version=1,
                status="unknown",
                category=FailureCategory.UNKNOWN_FAILURE.value,
                title="Unclassified CI/CD failure",
                confidence="unknown",
                matched_rule_ids=(),
                signals=normalized.signals,
                job_name=normalized.job_name,
                failed_steps=normalized.failed_steps,
                reason="No generic classification rule matched the normalized evidence.",
            )

        primary = matched_rules[0]
        return ClassificationResult(
            schema_version=1,
            status="classified",
            category=primary.category.value,
            title=primary.title,
            confidence=primary.confidence,
            matched_rule_ids=tuple(rule.rule_id for rule in matched_rules),
            signals=normalized.signals,
            job_name=normalized.job_name,
            failed_steps=normalized.failed_steps,
            reason=None,
        )


def _resolve_generic_rules_path() -> Path:
    """Resolve the generic rules file in source checkouts and installed workflows.

    A GitHub Actions job commonly installs this project as a wheel. In that case,
    the Python module lives in site-packages while the repository configuration
    remains in the checked-out ``cicd_recovery/config`` directory. The workflow
    can provide an explicit path through CICD_RECOVERY_GENERIC_RULES.
    """
    configured_path = os.environ.get("CICD_RECOVERY_GENERIC_RULES")
    if configured_path:
        rules_path = Path(configured_path).expanduser().resolve()
        if not rules_path.is_file():
            raise FileNotFoundError(
                "CICD_RECOVERY_GENERIC_RULES points to a missing file: "
                f"{rules_path}"
            )
        return rules_path

    # Prefer a project checkout discovered from the current working directory.
    for directory in (Path.cwd(), *Path.cwd().parents):
        candidate = directory / "config" / "generic-classification-rules.yaml"
        if candidate.is_file():
            return candidate.resolve()

    # Source-tree fallback for local development where imports come from src/.
    source_candidate = (
        Path(__file__).resolve().parents[3]
        / "config"
        / "generic-classification-rules.yaml"
    )
    if source_candidate.is_file():
        return source_candidate.resolve()

    raise FileNotFoundError(
        "Could not locate config/generic-classification-rules.yaml. "
        "Set CICD_RECOVERY_GENERIC_RULES to the checked-out rules file."
    )


@lru_cache(maxsize=1)
def get_default_classifier() -> GenericFailureClassifier:
    """Load the repository's shared generic rules once per Python process."""
    return GenericFailureClassifier(load_generic_rules(_resolve_generic_rules_path()))
