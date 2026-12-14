from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "debug-frontend.yml"


def test_debug_workflow_uses_only_generic_classification_rules():
    content = WORKFLOW.read_text(encoding="utf-8")
    assert "CICD_RECOVERY_GENERIC_RULES:" in content
    assert "generic-classification-rules.yaml" in content
    assert "config/rules.yaml" not in content
    assert "--rules" not in content


def test_debug_workflow_resolves_recovery_recipe_before_read_only_ai_fallback():
    content = WORKFLOW.read_text(encoding="utf-8")
    assert "recovery_resolution_required" in content
    assert "recovery_disposition == 'investigation_required'" in content
    assert "failure-agent-investigation" in content
    assert "recovery-validation" in content
    assert "unknown_failure == 'true'" not in content
    assert "remediation-approval:" not in content
    assert "remediation-execution:" not in content
    assert "commit-push:" not in content


def test_workflow_keeps_recovery_mutations_disabled():
    content = WORKFLOW.read_text(encoding="utf-8")
    for key in (
        "human_approval_required == false",
        "remediation_allowed == false",
        "commit_allowed == false",
        "push_allowed == false",
        "ci_retry_allowed == false",
    ):
        assert key in content
