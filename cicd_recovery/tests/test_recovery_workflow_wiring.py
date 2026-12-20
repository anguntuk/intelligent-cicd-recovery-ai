from __future__ import annotations

from pathlib import Path

import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = PROJECT_ROOT / ".github" / "workflows"


def _load_workflow(name: str) -> dict:
    # BaseLoader preserves GitHub's "on" key as a string (PyYAML 1.1 otherwise
    # interprets it as a boolean).
    return yaml.load((WORKFLOWS / name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def test_debug_workflow_calls_integration_only_after_successful_recovery_validation() -> None:
    workflow = _load_workflow("debug-frontend.yml")
    jobs = workflow["jobs"]
    validation = jobs["recovery-validation"]
    integration = jobs["recovery-approval-integration"]

    assert validation["needs"] == "diagnose"
    assert "needs.diagnose.outputs.classification_completed == 'true'" in validation["if"]
    assert validation["outputs"]["recovery_disposition"] == (
        "${{ steps.publish-outputs.outputs.recovery_disposition }}"
    )
    triage = jobs["failure-triage"]
    assert set(triage["needs"]) == {"diagnose", "recovery-validation"}
    assert "recovery-validation" in integration["needs"]
    assert "needs['recovery-validation'].result == 'success'" in integration["if"]
    assert "needs['recovery-validation'].outputs.candidate_prepared == 'true'" in integration["if"]
    assert integration["uses"] == "./.github/workflows/recovery-approval-integration.yml"
    assert integration["with"]["source_run_id"] == "${{ needs.diagnose.outputs.source_run_id }}"
    assert integration["with"]["source_sha"] == "${{ needs.diagnose.outputs.source_sha }}"
    assert integration["with"]["source_branch"] == "${{ needs.diagnose.outputs.source_branch }}"
    assert integration["with"]["validated_context_artifact"] == (
        "${{ needs['recovery-validation'].outputs.artifact_name }}"
    )


def test_integration_has_sequential_two_gate_and_publisher_dependencies() -> None:
    workflow = _load_workflow("recovery-approval-integration.yml")
    assert "workflow_call" in workflow["on"]
    jobs = workflow["jobs"]

    assert jobs["remediation-approval"]["uses"] == "./.github/workflows/recovery-approval-gate.yml"
    assert jobs["remediation-approval"]["with"]["approval_stage"] == "remediation"

    review = jobs["recovery-execution-and-patch-review"]
    assert review["needs"] == "remediation-approval"

    commit = jobs["commit-approval"]
    assert set(commit["needs"]) == {"remediation-approval", "recovery-execution-and-patch-review"}
    assert commit["uses"] == "./.github/workflows/recovery-approval-gate.yml"
    assert commit["with"]["approval_stage"] == "commit"

    publisher = jobs["controlled-publisher"]
    assert publisher["needs"] == "commit-approval"
    assert publisher["permissions"]["contents"] == "write"

    post_ci = jobs["post-recovery-ci"]
    assert post_ci["needs"] == "controlled-publisher"
    assert post_ci["permissions"]["actions"] == "write"


def test_both_approval_callers_have_actions_write_but_no_contents_write() -> None:
    workflow = _load_workflow("recovery-approval-integration.yml")
    jobs = workflow["jobs"]
    for job_name in ("remediation-approval", "commit-approval"):
        permissions = jobs[job_name]["permissions"]
        assert permissions["contents"] == "read"
        assert permissions["actions"] == "write"


def test_reusable_gate_verifies_real_digests_and_required_evidence() -> None:
    workflow = _load_workflow("recovery-approval-gate.yml")
    assert "workflow_call" in workflow["on"]
    verify_steps = workflow["jobs"]["verify-approval-context"]["steps"]
    verify_script = next(step["run"] for step in verify_steps if step.get("id") == "verify")
    assert 'sha256sum "$PATCH_FILE"' in verify_script
    assert 'sha256sum "$VALIDATION_REPORT"' in verify_script
    assert 'sha256sum "$REVIEW_REPORT"' in verify_script
    assert '.[0].command == "npm test"' in verify_script
    assert '.[1].command == "npm run build"' in verify_script


def test_generic_classifier_catalog_remains_free_of_remediation_instructions() -> None:
    rules = (PROJECT_ROOT / "cicd_recovery/config/generic-classification-rules.yaml").read_text(
        encoding="utf-8"
    ).lower()
    for forbidden in ("remediation_command", "approval_stage", "target_branch", "retry_command"):
        assert forbidden not in rules


def test_old_example_template_is_replaced_by_the_active_integration_workflow() -> None:
    assert (WORKFLOWS / "recovery-approval-integration.yml").is_file()
    assert not (
        PROJECT_ROOT / "cicd_recovery/templates/workflows/recovery-approval-integration.example.yml"
    ).exists()


def test_recovery_workflows_clean_build_side_effects_before_strict_workspace_check() -> None:
    debug = _load_workflow("debug-frontend.yml")
    recovery_steps = debug["jobs"]["recovery-validation"]["steps"]
    debug_names = [step.get("name", "") for step in recovery_steps]
    cleanup_name = "Restore generated Python build metadata and verify clean source"
    assert debug_names.index("Install recovery lifecycle package") < debug_names.index(cleanup_name)
    assert debug_names.index("Install frontend dependencies") < debug_names.index(cleanup_name)
    assert debug_names.index(cleanup_name) < debug_names.index(
        "Resolve known recipe, prepare isolated patch and run validation"
    )
    debug_cleanup = next(step["run"] for step in recovery_steps if step.get("name") == cleanup_name)
    assert 'git restore --source="$SOURCE_SHA" -- cicd_recovery/src/intelligent_cicd_recovery_local.egg-info/' in debug_cleanup
    assert "rm -rf cicd_recovery/build/" in debug_cleanup
    assert "git status --porcelain" in debug_cleanup

    integration = _load_workflow("recovery-approval-integration.yml")
    review_steps = integration["jobs"]["recovery-execution-and-patch-review"]["steps"]
    review_names = [step.get("name", "") for step in review_steps]
    assert review_names.index("Install recovery lifecycle package") < review_names.index(cleanup_name)
    assert review_names.index("Install frontend dependencies") < review_names.index(cleanup_name)
    assert review_names.index(cleanup_name) < review_names.index(
        "Reapply candidate, revalidate and review patch"
    )
    review_cleanup = next(step["run"] for step in review_steps if step.get("name") == cleanup_name)
    assert 'git restore --source="$SOURCE_SHA" -- cicd_recovery/src/intelligent_cicd_recovery_local.egg-info/' in review_cleanup
    assert "rm -rf cicd_recovery/build/" in review_cleanup
    assert "git status --porcelain" in review_cleanup
