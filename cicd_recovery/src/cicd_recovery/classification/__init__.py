"""Language-independent CI/CD failure classification."""

from cicd_recovery.classification.classifier import (
    GenericFailureClassifier,
    get_default_classifier,
)
from cicd_recovery.classification.models import (
    ClassificationResult,
    FailureCategory,
    NormalizedEvidence,
    NormalizedSignal,
)
from cicd_recovery.classification.rule_loader import GenericRuleSet, load_generic_rules

__all__ = [
    "ClassificationResult",
    "FailureCategory",
    "GenericFailureClassifier",
    "GenericRuleSet",
    "NormalizedEvidence",
    "NormalizedSignal",
    "get_default_classifier",
    "load_generic_rules",
]
