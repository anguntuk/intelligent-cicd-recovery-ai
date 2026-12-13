from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from cicd_recovery.classification.classifier import GenericFailureClassifier
from cicd_recovery.classification.models import FailureCategory
from cicd_recovery.classification.normalizer import normalize_failure_evidence
from cicd_recovery.classification.rule_loader import load_generic_rules

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
GENERIC_RULES_PATH = PACKAGE_ROOT / "config" / "generic-classification-rules.yaml"
FIXTURES = PACKAGE_ROOT / "fixtures" / "logs"


@pytest.fixture(scope="module")
def classifier() -> GenericFailureClassifier:
    return GenericFailureClassifier(load_generic_rules(GENERIC_RULES_PATH))


@pytest.mark.parametrize(
    "technology",
    ["nodejs", "python", "java", "go", "dotnet"],
)
def test_missing_resource_signatures_from_multiple_technologies_share_one_category(
    classifier, technology
):
    fixture = FIXTURES / technology / "missing_resource.log"
    result = classifier.classify(fixture.read_text(encoding="utf-8"))
    assert result.status == "classified"
    assert result.category == FailureCategory.MISSING_REQUIRED_RESOURCE.value
    assert "resource.not_found" in {signal.signal_id for signal in result.signals}


def test_missing_configuration_is_more_specific_than_generic_missing_resource(classifier):
    result = classifier.classify("Configuration file 'application.yaml' not found")
    assert result.category == FailureCategory.CONFIGURATION_FAILURE.value
    assert result.matched_rule_ids[0] == "generic_configuration_failure"
    assert "configuration.missing" in {signal.signal_id for signal in result.signals}


@pytest.mark.parametrize(
    "log",
    [
        "npm error ERESOLVE unable to resolve dependency tree",
        "Could not resolve all files for configuration ':compileClasspath'",
        "ERROR: ResolutionImpossible: conflicting dependencies found",
        "NU1107: Version conflict detected for PackageA",
    ],
)
def test_dependency_conflicts_share_one_category(classifier, log):
    assert classifier.classify(log).category == FailureCategory.DEPENDENCY_RESOLUTION_FAILURE.value


@pytest.mark.parametrize(
    "technology",
    ["python", "java", "go", "dotnet", "angular"],
)
def test_compilation_failures_from_multiple_technologies_share_one_category(
    classifier, technology
):
    fixture = FIXTURES / technology / "compilation_failure.log"
    result = classifier.classify(fixture.read_text(encoding="utf-8"))
    assert result.category == FailureCategory.COMPILATION_FAILURE.value


@pytest.mark.parametrize(
    "technology",
    ["python", "java", "go", "dotnet"],
)
def test_test_failures_from_multiple_technologies_share_one_category(classifier, technology):
    fixture = FIXTURES / technology / "test_failure.log"
    result = classifier.classify(fixture.read_text(encoding="utf-8"))
    assert result.category == FailureCategory.TEST_FAILURE.value


def test_nodejs_fixtures_are_examples_not_a_separate_rules_engine(classifier):
    expected = {
        "registry_timeout.log": FailureCategory.NETWORK_CONNECTIVITY_FAILURE.value,
        "registry_auth.log": FailureCategory.AUTHENTICATION_FAILURE.value,
        "dependency_conflict.log": FailureCategory.DEPENDENCY_RESOLUTION_FAILURE.value,
        "lint_failure.log": FailureCategory.LINT_OR_QUALITY_GATE_FAILURE.value,
        "typecheck_failure.log": FailureCategory.COMPILATION_FAILURE.value,
        "unit_test_failure.log": FailureCategory.TEST_FAILURE.value,
        "build_failure.log": FailureCategory.BUILD_FAILURE.value,
        "out_of_memory.log": FailureCategory.RESOURCE_EXHAUSTION.value,
        "security_gate_failure.log": FailureCategory.SECURITY_GATE_FAILURE.value,
    }
    for filename, category in expected.items():
        fixture = FIXTURES / "nodejs" / filename
        result = classifier.classify(fixture.read_text(encoding="utf-8"))
        assert result.category == category


def test_nodejs_missing_runtime_configuration_is_a_generic_configuration_failure(classifier):
    fixture = FIXTURES / "nodejs" / "missing_configuration.log"
    result = classifier.classify(fixture.read_text(encoding="utf-8"))
    assert result.category == FailureCategory.CONFIGURATION_FAILURE.value
    assert "configuration.missing" in {signal.signal_id for signal in result.signals}


def test_unknown_failure_remains_unknown(classifier):
    fixture = FIXTURES / "generic" / "unknown_failure.log"
    result = classifier.classify(fixture.read_text(encoding="utf-8"))
    assert result.status == "unknown"
    assert result.category == FailureCategory.UNKNOWN_FAILURE.value
    assert result.matched_rule_ids == ()


def test_normalizer_carries_failed_step_context(classifier):
    result = classifier.classify(
        "No such file or directory: config/settings.json",
        job={
            "name": "Build application",
            "steps": [
                {"name": "Install", "conclusion": "success"},
                {"name": "Build", "conclusion": "failure"},
            ],
        },
    )
    assert result.job_name == "Build application"
    assert result.failed_steps == ("Build",)


def test_classification_contract_contains_no_recovery_authorization(classifier):
    payload = classifier.classify("ENOENT: no such file or directory").to_dict()
    assert payload["category"] == FailureCategory.MISSING_REQUIRED_RESOURCE.value
    for forbidden in ("remediation", "approval_required", "retry_candidate", "validation_commands"):
        assert forbidden not in payload


def test_generic_catalog_contains_classification_only_fields():
    document = yaml.safe_load(GENERIC_RULES_PATH.read_text(encoding="utf-8"))
    forbidden_fields = {
        "remediation", "validation", "approval_required", "retry_candidate",
        "verified", "target_branch", "commands", "retry",
    }
    for rule in document["rules"]:
        assert not (forbidden_fields & set(rule))
    for signal in document["signals"]:
        assert not (forbidden_fields & set(signal))


def test_normalizer_rejects_invalid_evidence_options(classifier):
    with pytest.raises(ValueError, match="max_evidence_per_signal"):
        normalize_failure_evidence(
            "ENOENT", classifier.rule_set.signals, max_evidence_per_signal="many"
        )


@pytest.mark.parametrize(
    ("log", "expected_category"),
    [
        ("403 Forbidden: insufficient permissions to access resource", FailureCategory.AUTHORIZATION_FAILURE.value),
        ("Failed to upload artifact: storage quota exceeded", FailureCategory.ARTIFACT_TRANSFER_FAILURE.value),
        ("Deployment failed: readiness probe failed", FailureCategory.DEPLOYMENT_FAILURE.value),
        ("Terraform apply failed: failed to create resource", FailureCategory.INFRASTRUCTURE_FAILURE.value),
        ("The hosted runner lost communication with the server", FailureCategory.RUNNER_INTERRUPTION.value),
        ("Operation timed out waiting for service readiness", FailureCategory.TIMEOUT_FAILURE.value),
        ("Invalid configuration: configuration validation failed", FailureCategory.CONFIGURATION_FAILURE.value),
        ("SECURITY_GATE_FAILURE: 1 critical vulnerability found", FailureCategory.SECURITY_GATE_FAILURE.value),
    ],
)
def test_other_generic_failure_categories(log, expected_category, classifier):
    assert classifier.classify(log).category == expected_category


def test_runtime_config_missing_scenario_is_classified_as_configuration_failure(classifier):
    log = (
        "Error: ENOENT: no such file or directory, open "
        "'frontend/src/runtime-config.json'"
    )
    result = classifier.classify(log)
    assert result.category == FailureCategory.CONFIGURATION_FAILURE.value
    assert result.matched_rule_ids[0] == "generic_configuration_failure"
    assert {signal.signal_id for signal in result.signals} == {
        "resource.not_found", "configuration.missing"
    }
