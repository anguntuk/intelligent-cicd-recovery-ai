from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "debug-frontend.yml"


def _jobs() -> dict:
    # BaseLoader preserves GitHub's `on` key as text and avoids YAML 1.1 bool coercion.
    document = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    return document["jobs"]


def test_recovery_resolution_runs_after_classification_and_before_ai():
    jobs = _jobs()
    assert "diagnose" in jobs
    assert "recovery-validation" in jobs
    resolver = jobs["recovery-validation"]
    assert resolver["needs"] == "diagnose"
    assert "classification_completed == 'true'" in resolver["if"]
    assert resolver["outputs"]["recovery_disposition"] == (
        "${{ steps.publish-outputs.outputs.recovery_disposition }}"
    )


def test_known_recipe_route_skips_ai_and_proceeds_to_approval():
    jobs = _jobs()
    agent = jobs["failure-agent-investigation"]
    assert "recovery-validation" in agent["needs"]
    assert "needs['recovery-validation'].outputs.recovery_disposition == 'investigation_required'" in agent["if"]
    resolver_script = next(
        step["run"] for step in jobs["recovery-validation"]["steps"]
        if step.get("name") == "Publish recovery candidate outputs"
    )
    assert '.disposition == "recoverable"' in resolver_script
    assert '.disposition == "investigation_required"' in resolver_script
    approval = jobs["recovery-approval-integration"]
    assert "needs['recovery-validation'].outputs.candidate_prepared == 'true'" in approval["if"]
    assert approval["uses"] == "./.github/workflows/recovery-approval-integration.yml"


def test_triage_attaches_resolver_decision_before_ai_route_is_selected():
    triage = _jobs()["failure-triage"]
    assert "recovery-validation" in triage["needs"]
    download = next(step for step in triage["steps"] if step.get("name") == "Download recovery resolver decision")
    assert download["with"]["name"] == "recovery-resolution-${{ needs.diagnose.outputs.source_run_id }}"
    attach = next(step for step in triage["steps"] if step.get("name") == "Verify classification and attach recovery resolution")
    script = attach["run"]
    assert 'resolution_path = Path("recovery-resolution/recovery-preparation.json")' in script
    assert 'report["routing"]["failure_investigation_required"] = not eligible' in script


def test_ai_requires_an_explicit_no_matching_recipe_disposition():
    jobs = _jobs()
    agent = jobs["failure-agent-investigation"]
    steps = agent["steps"]
    verify = next(step for step in steps if step.get("name") == "Verify report and source revision")
    script = verify["run"]
    assert '.recovery_resolution.disposition == "investigation_required"' in script
    assert '.recovery_resolution.status == "no_applicable_recipe"' in script
    assert agent["permissions"] == {"contents": "read", "actions": "read", "id-token": "write"}


def test_ai_investigation_remains_read_only_and_checks_out_exact_source_sha():
    agent = _jobs()["failure-agent-investigation"]
    steps = agent["steps"]
    checkout = next(step for step in steps if step.get("name") == "Checkout exact failed source commit (read-only)")
    assert checkout["with"]["persist-credentials"] == "false"
    assert checkout["with"]["ref"] == "${{ needs.diagnose.outputs.source_sha }}"
    assert any(step.get("name") == "Run read-only AI repository investigation" for step in steps)


def test_no_legacy_node_specific_remediation_jobs_exist_in_debug_workflow():
    jobs = _jobs()
    forbidden = {
        "first-approval-clock", "remediation-approval", "first-approval-watchdog",
        "remediation-execution", "remediation-review", "second-approval-clock",
        "commit-approval", "second-approval-watchdog", "commit-push",
    }
    assert not (forbidden & set(jobs))
