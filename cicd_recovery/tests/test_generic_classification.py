from __future__ import annotations

from pathlib import Path

import pytest

from cicd_recovery.classification.classifier import GenericFailureClassifier
from cicd_recovery.classification.models import FailureCategory
from cicd_recovery.classification.normalizer import normalize_failure_evidence
from cicd_recovery.classification.rule_loader import load_generic_rules
from cicd_recovery.analyzer import analyze_job
from cicd_recovery.rules import load_rules

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
GENERIC_RULES_PATH = PACKAGE_ROOT / "config" / "generic-classification-rules.yaml"
LEGACY_RULES_PATH = PACKAGE_ROOT / "config" / "rules.yaml"


@pytest.fixture(scope="module")
def classifier() -> GenericFailureClassifier:
    return GenericFailureClassifier(load_generic_rules(GENERIC_RULES_PATH))


@pytest.mark.parametrize(
    ("log", "expected"),
    [
        (
            "Error: ENOENT: no such file or directory, open 'assets/app.json'",
            FailureCategory.MISSING_REQUIRED_RESOURCE.value,
        ),
        (
            "Traceback: FileNotFoundError: [Errno 2] No such file or directory: 'settings.json'",
            FailureCategory.MISSING_REQUIRED_RESOURCE.value,
        ),
        (
            "java.io.FileNotFoundException: application.properties (No such file or directory)",
            FailureCategory.MISSING_REQUIRED_RESOURCE.value,
        ),
        (
            "open config.yaml: no such file or directory",
            FailureCategory.MISSING_REQUIRED_RESOURCE.value,
        ),
        (
            "System.IO.FileNotFoundException: Could not find file 'appsettings.json'",
            FailureCategory.MISSING_REQUIRED_RESOURCE.value,
        ),
    ],
)
def test_missing_resource_signatures_across_languages(classifier, log, expected):
    result = classifier.classify(log)
    assert result.status == "classified"
    assert result.category == expected
    assert "resource.not_found" in {signal.signal_id for signal in result.signals}


def test_missing_configuration_is_more_specific_than_generic_missing_resource(classifier):
    log = "Configuration file 'application.yaml' not found"
    result = classifier.classify(log)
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
    "log",
    [
        "src/main/java/App.java: error: cannot find symbol",
        "error CS0246: The type or namespace name could not be found",
        "src/app.ts(12,4): error TS2322: Type mismatch",
        "error[E0308]: mismatched types",
        "SyntaxError: invalid syntax",
        "# example.com/service\n./main.go:12:2: undefined: NewClient",
        "Error NG8001: 'app-widget' is not a known element",
        "Module build failed: Unexpected token in src/App.jsx",
    ],
)
def test_compilation_errors_share_one_category(classifier, log):
    assert classifier.classify(log).category == FailureCategory.COMPILATION_FAILURE.value


@pytest.mark.parametrize(
    "log",
    [
        "Tests run: 8, Failures: 1, Errors: 0, Skipped: 0",
        "--- FAIL: TestPayment (0.02s)",
        "FAILED tests/test_api.py::test_status",
        "Test Suites: 1 failed, 2 total",
        "Test run failed: 1 test failed",
    ],
)
def test_test_failures_share_one_category(classifier, log):
    assert classifier.classify(log).category == FailureCategory.TEST_FAILURE.value


def test_network_and_security_failures_are_generic(classifier):
    assert classifier.classify("dial tcp: lookup example.com: temporary failure in name resolution").category == (
        FailureCategory.NETWORK_CONNECTIVITY_FAILURE.value
    )
    assert classifier.classify("SECURITY_GATE_FAILURE: 1 critical vulnerability found").category == (
        FailureCategory.SECURITY_GATE_FAILURE.value
    )


def test_unknown_failure_remains_unknown(classifier):
    result = classifier.classify("DEMO_UNCLASSIFIED_ERROR: upstream compiler state ZQ-418")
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


def test_generic_classification_does_not_contain_remediation_authorization(classifier):
    result = classifier.classify("ENOENT: no such file or directory")
    payload = result.to_dict()
    assert payload["category"] == "missing_required_resource"
    assert "remediation" not in payload
    assert "approval_required" not in payload
    assert "retry_candidate" not in payload


def test_analyzer_adds_generic_classification_without_changing_legacy_diagnosis():
    legacy_rules = load_rules(LEGACY_RULES_PATH)
    result = analyze_job(
        job={"id": 10, "name": "Node frontend", "conclusion": "failure", "steps": []},
        raw_log="error TS2322: Type 'string' is not assignable to type 'number'.",
        rules=legacy_rules,
    )
    # Existing technology-specific diagnosis remains the workflow's decision source.
    assert result["diagnosis"]["category"] == "typescript_compilation_failure"
    # Generic classification is additive and language-independent.
    assert result["generic_classification"]["category"] == "compilation_failure"
    assert result["generic_classification"]["status"] == "classified"


def test_existing_fixture_unknown_stays_unknown_in_generic_classifier(classifier):
    fixture = PACKAGE_ROOT / "fixtures" / "logs" / "unknown_failure.log"
    result = classifier.classify(fixture.read_text(encoding="utf-8"))
    assert result.category == FailureCategory.UNKNOWN_FAILURE.value


@pytest.mark.parametrize(
    ("fixture_name", "expected_category"),
    [
        ("registry_timeout.log", FailureCategory.NETWORK_CONNECTIVITY_FAILURE.value),
        ("registry_auth.log", FailureCategory.AUTHENTICATION_FAILURE.value),
        ("dependency_conflict.log", FailureCategory.DEPENDENCY_RESOLUTION_FAILURE.value),
        ("lint_failure.log", FailureCategory.LINT_OR_QUALITY_GATE_FAILURE.value),
        ("typecheck_failure.log", FailureCategory.COMPILATION_FAILURE.value),
        ("unit_test_failure.log", FailureCategory.TEST_FAILURE.value),
        ("build_failure.log", FailureCategory.BUILD_FAILURE.value),
        ("out_of_memory.log", FailureCategory.RESOURCE_EXHAUSTION.value),
        ("security_gate_failure.log", FailureCategory.SECURITY_GATE_FAILURE.value),
        ("unknown_failure.log", FailureCategory.UNKNOWN_FAILURE.value),
    ],
)
def test_existing_fixtures_receive_generic_categories(classifier, fixture_name, expected_category):
    fixture = PACKAGE_ROOT / "fixtures" / "logs" / fixture_name
    result = classifier.classify(fixture.read_text(encoding="utf-8"))
    assert result.category == expected_category


def test_generic_catalog_contains_classification_only_fields():
    import yaml

    document = yaml.safe_load(GENERIC_RULES_PATH.read_text(encoding="utf-8"))
    forbidden_fields = {
        "remediation",
        "validation",
        "approval_required",
        "retry_candidate",
        "verified",
        "target_branch",
    }
    for rule in document["rules"]:
        assert not (forbidden_fields & set(rule))


def test_normalizer_rejects_invalid_evidence_limits(classifier):
    with pytest.raises(ValueError, match="max_evidence_per_signal"):
        normalize_failure_evidence(
            "ENOENT", classifier.rule_set.signals, max_evidence_per_signal="many"
        )


@pytest.mark.parametrize(
    ("log", "expected_category"),
    [
        (
            "403 Forbidden: insufficient permissions to access resource",
            FailureCategory.AUTHORIZATION_FAILURE.value,
        ),
        (
            "Failed to upload artifact: storage quota exceeded",
            FailureCategory.ARTIFACT_TRANSFER_FAILURE.value,
        ),
        ("Deployment failed: readiness probe failed", FailureCategory.DEPLOYMENT_FAILURE.value),
        (
            "Terraform apply failed: failed to create resource",
            FailureCategory.INFRASTRUCTURE_FAILURE.value,
        ),
        (
            "The hosted runner lost communication with the server",
            FailureCategory.RUNNER_INTERRUPTION.value,
        ),
        (
            "Operation timed out waiting for service readiness",
            FailureCategory.TIMEOUT_FAILURE.value,
        ),
        (
            "Invalid configuration: configuration validation failed",
            FailureCategory.CONFIGURATION_FAILURE.value,
        ),
    ],
)
def test_other_generic_failure_categories(log, expected_category, classifier):
    assert classifier.classify(log).category == expected_category


def test_legacy_unknown_can_have_an_advisory_generic_category():
    legacy_rules = load_rules(LEGACY_RULES_PATH)
    result = analyze_job(
        job={"id": 11, "name": "Java compile", "conclusion": "failure", "steps": []},
        raw_log="src/main/java/App.java: error: cannot find symbol",
        rules=legacy_rules,
    )
    assert result["diagnosis"]["category"] == "unknown"
    assert result["generic_classification"]["category"] == FailureCategory.COMPILATION_FAILURE.value
    assert result["diagnosis"]["unknown_triage"]["remediation_allowed"] is False


def test_runtime_config_missing_scenario_maps_to_generic_configuration_failure(classifier):
    log = (
        "Error: ENOENT: no such file or directory, open "
        "'frontend/src/runtime-config.json'"
    )
    result = classifier.classify(log)
    assert result.category == FailureCategory.CONFIGURATION_FAILURE.value
    assert result.matched_rule_ids[0] == "generic_configuration_failure"
    assert {signal.signal_id for signal in result.signals} == {
        "resource.not_found",
        "configuration.missing",
    }
