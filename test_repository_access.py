"""Tests for shared repository path filtering and best-effort redaction.

Run from the repository root:
    python -m pytest tests/test_repository_access.py -v
"""

import pytest

from agent_framework.safety.repository_access import (
    is_sensitive_path,
    redact_sensitive_text,
)


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".env.local",
        ".env.production",
        ".envrc",
        ".aws",
        ".aws/credentials",
        ".ssh/id_ed25519",
        ".docker/config.json",
        "credentials",
        "frontend/secrets/secrets.json",
        "id_rsa",
        "id_ecdsa",
        "service-account.json",
        "signing-key.pem",
        "certificate.p12",
        "terraform.tfstate",
    ],
)
def test_detects_sensitive_paths(path: str) -> None:
    assert is_sensitive_path(path) is True


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "frontend/scripts/build.js",
        ".github/workflows/frontend-ci.yml",
        "src/agent_framework/tools/inspect_file.py",
    ],
)
def test_allows_normal_repository_paths(path: str) -> None:
    assert is_sensitive_path(path) is False


def test_redacts_common_assignment_values() -> None:
    source = 'api_key = "value-should-not-leak"\npassword: hunter2\n'
    result = redact_sensitive_text(source)

    assert "value-should-not-leak" not in result
    assert "hunter2" not in result
    assert result.count("[REDACTED]") == 2


def test_redacts_json_secret_values() -> None:
    source = '{"client_secret": "json-secret-value", "mode": "test"}'
    result = redact_sensitive_text(source)

    assert "json-secret-value" not in result
    assert '"mode": "test"' in result


def test_redacts_authorization_bearer_header() -> None:
    source = "Authorization: Bearer bearer-value-should-not-leak"
    result = redact_sensitive_text(source)

    assert "bearer-value-should-not-leak" not in result
    assert "[REDACTED]" in result


def test_redacts_github_token_format() -> None:
    secret = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"
    result = redact_sensitive_text(f"GITHUB_TOKEN={secret}")

    assert secret not in result
    assert "[REDACTED" in result


def test_redacts_aws_access_key_identifier() -> None:
    secret = "AKIAIOSFODNN7EXAMPLE"
    result = redact_sensitive_text(f"access_key={secret}")

    assert secret not in result
    assert "[REDACTED" in result


def test_redacts_private_key_block() -> None:
    source = (
        "-----BEGIN PRIVATE KEY-----\n"
        "private-material-should-not-leak\n"
        "-----END PRIVATE KEY-----"
    )
    result = redact_sensitive_text(source)

    assert "private-material-should-not-leak" not in result
    assert "[REDACTED PRIVATE KEY]" in result


def test_leaves_ordinary_text_unchanged() -> None:
    source = "Build failed because runtime-config.json was not found."
    assert redact_sensitive_text(source) == source
