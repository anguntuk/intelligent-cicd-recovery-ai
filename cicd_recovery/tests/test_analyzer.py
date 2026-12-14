from pathlib import Path

from cicd_recovery.analyzer import analyze_job, build_report
from cicd_recovery.classification.classifier import GenericFailureClassifier
from cicd_recovery.classification.rule_loader import load_generic_rules
from cicd_recovery.classification.models import FailureCategory

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
GENERIC_RULES = PACKAGE_ROOT / "config" / "generic-classification-rules.yaml"


def _classifier():
    return GenericFailureClassifier(load_generic_rules(GENERIC_RULES))


def test_analyzer_uses_generic_classification_as_authoritative_result():
    result = analyze_job(
        job={
            "id": 123,
            "name": "Java build",
            "conclusion": "failure",
            "steps": [
                {"name": "Resolve dependencies", "conclusion": "success"},
                {"name": "Compile", "conclusion": "failure", "number": 4},
            ],
        },
        raw_log="src/main/java/App.java:22: error: cannot find symbol",
        classifier=_classifier(),
    )
    assert result["classification"]["category"] == FailureCategory.COMPILATION_FAILURE.value
    assert result["classification"]["status"] == "classified"
    assert result["failed_steps"] == [
        {"name": "Compile", "conclusion": "failure", "number": 4}
    ]
    assert "diagnosis" not in result


def test_unknown_failure_is_reported_without_remediation_authorization():
    analysis = analyze_job(
        job={"id": 456, "name": "Build", "conclusion": "failure", "steps": []},
        raw_log="DEMO_UNCLASSIFIED_ERROR: upstream system reported state QX-901",
        classifier=_classifier(),
    )
    assert analysis["classification"]["category"] == FailureCategory.UNKNOWN_FAILURE.value

    report = build_report(
        repository="octo-org/demo",
        run={
            "id": 456,
            "name": "CI",
            "head_branch": "feature/classification",
            "head_sha": "a" * 40,
            "conclusion": "failure",
        },
        jobs=[{"id": 456}],
        analyses=[analysis],
    )
    assert report["routing"]["recovery_resolution_required"] is True
    assert report["routing"]["failure_investigation_required"] is False
    assert report["routing"]["human_approval_required"] is False
    assert report["routing"]["remediation_allowed"] is False
    assert report["routing"]["commit_allowed"] is False
    assert report["routing"]["push_allowed"] is False
    assert report["routing"]["ci_retry_allowed"] is False


def test_report_records_selected_attempt_and_latest_attempt():
    report = build_report(
        repository="octo-org/demo",
        run={"id": 123, "name": "CI", "run_attempt": 1, "latest_run_attempt": 2},
        jobs=[],
        analyses=[],
    )
    assert report["workflow_run"]["run_attempt"] == 1
    assert report["workflow_run"]["latest_run_attempt"] == 2
    assert report["routing"]["recovery_resolution_required"] is False
    assert report["routing"]["failure_investigation_required"] is False


def test_analyzer_redacts_log_excerpt_before_reporting():
    result = analyze_job(
        job={"name": "CI", "conclusion": "failure", "steps": []},
        raw_log="Authorization: Bearer ghp_abcdefghijklmnopqrstuvwxyz1234567890\nENOENT: file missing",
        classifier=_classifier(),
    )
    assert "ghp_abcdefghijklmnopqrstuvwxyz1234567890" not in result["sanitized_log_excerpt"]
