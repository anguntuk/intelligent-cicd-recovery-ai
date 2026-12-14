from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.run_repository_agent import _load_failure_context


def _report(*, resolved: bool) -> dict:
    routing = {
        "recovery_resolution_required": not resolved,
        "failure_investigation_required": resolved,
        "human_approval_required": False,
        "remediation_allowed": False,
        "commit_allowed": False,
        "push_allowed": False,
        "ci_retry_allowed": False,
    }
    report = {
        "repository": "sample/project",
        "routing": routing,
        "analyses": [{"classification": {"category": "test_failure"}}],
    }
    if resolved:
        report["recovery_resolution"] = {
            "status": "no_applicable_recipe",
            "disposition": "investigation_required",
            "recipe_id": None,
        }
    return report


def test_agent_rejects_classification_report_before_recovery_resolution(tmp_path: Path) -> None:
    path = tmp_path / "classification.json"
    path.write_text(json.dumps(_report(resolved=False)), encoding="utf-8")
    with pytest.raises(ValueError, match="Recovery resolution must finish"):
        _load_failure_context(path)


def test_agent_accepts_only_explicit_no_recipe_resolution(tmp_path: Path) -> None:
    path = tmp_path / "triage.json"
    path.write_text(json.dumps(_report(resolved=True)), encoding="utf-8")
    report, analyses = _load_failure_context(path)
    assert report["recovery_resolution"]["status"] == "no_applicable_recipe"
    assert len(analyses) == 1
