from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "debug-frontend.yml"


def _jobs() -> dict:
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return document["jobs"]


def test_all_failed_jobs_are_sent_to_read_only_investigation_until_knowledge_resolver_exists():
    jobs = _jobs()
    assert "diagnose" in jobs
    assert "failure-triage" in jobs
    assert "failure-agent-investigation" in jobs
    assert "failure-agent-investigation" in jobs["failure-triage"].get("needs", []) or (
        "failure-triage" in jobs["failure-agent-investigation"].get("needs", [])
    )
    assert "failure_investigation_required" in WORKFLOW.read_text(encoding="utf-8")


def test_workflow_has_no_legacy_node_specific_remediation_approval_jobs():
    jobs = _jobs()
    forbidden = {
        "first-approval-clock", "remediation-approval", "first-approval-watchdog",
        "remediation-execution", "remediation-review", "second-approval-clock",
        "commit-approval", "second-approval-watchdog", "commit-push",
    }
    assert not (forbidden & set(jobs))


def test_ai_investigation_is_read_only_and_uses_exact_source_sha():
    jobs = _jobs()
    agent = jobs["failure-agent-investigation"]
    assert agent["permissions"] == {"contents": "read", "actions": "read"}
    steps = agent["steps"]
    checkout = next(step for step in steps if step.get("name") == "Checkout exact failed source commit (read-only)")
    assert checkout["with"]["persist-credentials"] is False
    assert checkout["with"]["ref"] == "${{ needs.diagnose.outputs.source_sha }}"
    assert any(step.get("name") == "Run read-only AI repository investigation" for step in steps)
