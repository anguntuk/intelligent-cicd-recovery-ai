"""Load and validate the shared generic classification signal and rule catalog."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from cicd_recovery.classification.models import FailureCategory


@dataclass(frozen=True)
class SignalDefinition:
    signal_id: str
    patterns: tuple[re.Pattern[str], ...]
    strength: str


@dataclass(frozen=True)
class GenericClassificationRule:
    rule_id: str
    category: FailureCategory
    title: str
    priority: int
    any_signals: tuple[str, ...]
    all_signals: tuple[str, ...]
    confidence: str


@dataclass(frozen=True)
class GenericRuleSet:
    version: int
    signals: tuple[SignalDefinition, ...]
    rules: tuple[GenericClassificationRule, ...]


def _as_nonempty_string(value: Any, field: str, owner: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{owner}: '{field}' must be a non-empty string")
    return value.strip()


def _as_string_list(value: Any, field: str, owner: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(
        isinstance(item, str) and item.strip() for item in value
    ):
        raise ValueError(f"{owner}: '{field}' must be a list of non-empty strings")
    return tuple(item.strip() for item in value)


def load_generic_rules(path: str | Path) -> GenericRuleSet:
    """Load a generic classification catalog without loading remediation settings."""
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"Generic classification rules file not found: {source}")
    try:
        document = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in generic classification rules {source}: {exc}") from exc
    if not isinstance(document, dict):
        raise ValueError("Generic classification rules document must be a YAML mapping")

    version = document.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("Generic classification rules must define a positive integer version")

    raw_signals = document.get("signals")
    raw_rules = document.get("rules")
    if not isinstance(raw_signals, list) or not raw_signals:
        raise ValueError("Generic classification rules must contain a non-empty 'signals' list")
    if not isinstance(raw_rules, list) or not raw_rules:
        raise ValueError("Generic classification rules must contain a non-empty 'rules' list")

    signals: list[SignalDefinition] = []
    seen_signal_ids: set[str] = set()
    for item in raw_signals:
        if not isinstance(item, dict):
            raise ValueError("Each generic signal must be a YAML mapping")
        signal_id = _as_nonempty_string(item.get("id"), "id", "Generic signal")
        if signal_id in seen_signal_ids:
            raise ValueError(f"Duplicate generic signal id: {signal_id}")
        seen_signal_ids.add(signal_id)
        raw_patterns = item.get("patterns")
        if not isinstance(raw_patterns, list) or not raw_patterns:
            raise ValueError(f"Signal {signal_id}: patterns must be a non-empty list")
        try:
            patterns = tuple(re.compile(str(pattern)) for pattern in raw_patterns)
        except re.error as exc:
            raise ValueError(f"Signal {signal_id}: invalid regular expression: {exc}") from exc
        strength = str(item.get("strength", "medium")).strip().lower()
        if strength not in {"high", "medium", "low"}:
            raise ValueError(f"Signal {signal_id}: strength must be high, medium or low")
        signals.append(SignalDefinition(signal_id, patterns, strength))

    rules: list[GenericClassificationRule] = []
    seen_rule_ids: set[str] = set()
    allowed_categories = {category.value: category for category in FailureCategory}
    for item in raw_rules:
        if not isinstance(item, dict):
            raise ValueError("Each generic classification rule must be a YAML mapping")
        rule_id = _as_nonempty_string(item.get("id"), "id", "Generic rule")
        if rule_id in seen_rule_ids:
            raise ValueError(f"Duplicate generic classification rule id: {rule_id}")
        seen_rule_ids.add(rule_id)
        category_value = _as_nonempty_string(item.get("category"), "category", f"Rule {rule_id}")
        if category_value not in allowed_categories:
            raise ValueError(f"Rule {rule_id}: unsupported generic category {category_value!r}")
        title = _as_nonempty_string(item.get("title"), "title", f"Rule {rule_id}")
        priority_raw = item.get("priority")
        if isinstance(priority_raw, bool) or not isinstance(priority_raw, int):
            raise ValueError(f"Rule {rule_id}: priority must be an integer")
        any_signals = _as_string_list(item.get("any_signals"), "any_signals", f"Rule {rule_id}")
        all_signals = _as_string_list(item.get("all_signals"), "all_signals", f"Rule {rule_id}")
        if not any_signals and not all_signals:
            raise ValueError(
                f"Rule {rule_id}: define at least one any_signals or all_signals entry"
            )
        unknown_signals = sorted((set(any_signals) | set(all_signals)) - seen_signal_ids)
        if unknown_signals:
            names = ", ".join(unknown_signals)
            raise ValueError(f"Rule {rule_id}: references undefined signal(s): {names}")
        confidence = str(item.get("confidence", "medium")).strip().lower()
        if confidence not in {"high", "medium", "low"}:
            raise ValueError(f"Rule {rule_id}: confidence must be high, medium or low")
        rules.append(GenericClassificationRule(
            rule_id=rule_id,
            category=allowed_categories[category_value],
            title=title,
            priority=priority_raw,
            any_signals=any_signals,
            all_signals=all_signals,
            confidence=confidence,
        ))

    return GenericRuleSet(
        version=version,
        signals=tuple(signals),
        rules=tuple(sorted(rules, key=lambda rule: rule.priority, reverse=True)),
    )
