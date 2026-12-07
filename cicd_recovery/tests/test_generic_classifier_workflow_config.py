from pathlib import Path


def test_debug_workflow_supplies_generic_classification_rules_path():
    repository_root = Path(__file__).resolve().parents[2]
    workflow = repository_root / ".github" / "workflows" / "debug-frontend.yml"
    content = workflow.read_text(encoding="utf-8")

    assert content.count("CICD_RECOVERY_GENERIC_RULES:") == 1
    assert "controller/cicd_recovery/config/generic-classification-rules.yaml" in content


def test_debug_workflow_reports_generic_category_as_advisory_only():
    repository_root = Path(__file__).resolve().parents[2]
    workflow = repository_root / ".github" / "workflows" / "debug-frontend.yml"
    content = workflow.read_text(encoding="utf-8")

    assert "Generic classification (advisory)" in content
    assert "generic_classification.category" in content
    # Existing legacy category remains the current routing authority.
    assert '.diagnosis.category == "unknown"' in content
