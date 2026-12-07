"""Typed contracts for generic, technology-independent failure classification."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum


class FailureCategory(str, Enum):
    """Canonical failure categories shared across languages and build technologies."""

    MISSING_REQUIRED_RESOURCE = "missing_required_resource"
    CONFIGURATION_FAILURE = "configuration_failure"
    DEPENDENCY_RESOLUTION_FAILURE = "dependency_resolution_failure"
    AUTHENTICATION_FAILURE = "authentication_failure"
    AUTHORIZATION_FAILURE = "authorization_failure"
    NETWORK_CONNECTIVITY_FAILURE = "network_connectivity_failure"
    COMPILATION_FAILURE = "compilation_failure"
    BUILD_FAILURE = "build_failure"
    TEST_FAILURE = "test_failure"
    LINT_OR_QUALITY_GATE_FAILURE = "lint_or_quality_gate_failure"
    SECURITY_GATE_FAILURE = "security_gate_failure"
    RESOURCE_EXHAUSTION = "resource_exhaustion"
    ARTIFACT_TRANSFER_FAILURE = "artifact_transfer_failure"
    DEPLOYMENT_FAILURE = "deployment_failure"
    INFRASTRUCTURE_FAILURE = "infrastructure_failure"
    RUNNER_INTERRUPTION = "runner_interruption"
    TIMEOUT_FAILURE = "timeout_failure"
    UNKNOWN_FAILURE = "unknown_failure"


@dataclass(frozen=True)
class NormalizedSignal:
    """A technology-neutral signal extracted from raw CI/CD evidence."""

    signal_id: str
    strength: str
    evidence: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["evidence"] = list(self.evidence)
        return data


@dataclass(frozen=True)
class NormalizedEvidence:
    """Normalized evidence passed to the generic rule matcher."""

    signals: tuple[NormalizedSignal, ...]
    job_name: str | None = None
    failed_steps: tuple[str, ...] = ()

    @property
    def signal_ids(self) -> frozenset[str]:
        return frozenset(signal.signal_id for signal in self.signals)

    def to_dict(self) -> dict[str, object]:
        return {
            "signals": [signal.to_dict() for signal in self.signals],
            "job_name": self.job_name,
            "failed_steps": list(self.failed_steps),
        }


@dataclass(frozen=True)
class ClassificationResult:
    """Result of generic classification; contains no remediation authorization."""

    schema_version: int
    status: str
    category: str
    title: str
    confidence: str
    matched_rule_ids: tuple[str, ...]
    signals: tuple[NormalizedSignal, ...]
    job_name: str | None = None
    failed_steps: tuple[str, ...] = ()
    reason: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "status": self.status,
            "category": self.category,
            "title": self.title,
            "confidence": self.confidence,
            "matched_rule_ids": list(self.matched_rule_ids),
            "signals": [signal.to_dict() for signal in self.signals],
            "job_name": self.job_name,
            "failed_steps": list(self.failed_steps),
            "reason": self.reason,
        }
