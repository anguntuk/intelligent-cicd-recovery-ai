from __future__ import annotations

from pathlib import Path

import pytest

from cicd_recovery.classification.classifier import (
    _resolve_generic_rules_path,
    get_default_classifier,
)


def test_explicit_generic_rules_environment_path_is_used(monkeypatch, tmp_path: Path):
    rules_file = tmp_path / "generic-classification-rules.yaml"
    rules_file.write_text(
        "version: 1\n"
        "signals:\n"
        "  - id: resource.not_found\n"
        "    strength: high\n"
        "    patterns: [ENOENT]\n"
        "rules:\n"
        "  - id: missing_resource\n"
        "    category: missing_required_resource\n"
        "    title: Missing required resource\n"
        "    priority: 10\n"
        "    any_signals: [resource.not_found]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CICD_RECOVERY_GENERIC_RULES", str(rules_file))
    get_default_classifier.cache_clear()
    try:
        assert _resolve_generic_rules_path() == rules_file.resolve()
        classifier = get_default_classifier()
        assert classifier.rule_set.rules[0].rule_id == "missing_resource"
    finally:
        get_default_classifier.cache_clear()


def test_explicit_missing_generic_rules_path_fails_clearly(monkeypatch, tmp_path: Path):
    missing = tmp_path / "does-not-exist.yaml"
    monkeypatch.setenv("CICD_RECOVERY_GENERIC_RULES", str(missing))
    with pytest.raises(FileNotFoundError, match="CICD_RECOVERY_GENERIC_RULES"):
        _resolve_generic_rules_path()


def test_default_classifier_finds_rules_from_project_working_directory(monkeypatch):
    package_root = Path(__file__).resolve().parents[1]
    monkeypatch.delenv("CICD_RECOVERY_GENERIC_RULES", raising=False)
    monkeypatch.chdir(package_root)
    get_default_classifier.cache_clear()
    try:
        assert _resolve_generic_rules_path() == (
            package_root / "config" / "generic-classification-rules.yaml"
        ).resolve()
        assert get_default_classifier().rule_set.rules
    finally:
        get_default_classifier.cache_clear()
