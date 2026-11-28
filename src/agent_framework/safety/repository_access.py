"""Shared repository path filtering and best-effort secret redaction.

These helpers are defense-in-depth controls for read-only repository tools.
They are not a complete secret scanner or filesystem sandbox. Do not use them
as the sole justification for sending confidential source code to an external
LLM provider.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePath


SENSITIVE_DIRECTORY_NAMES = frozenset(
    {
        ".git",
        ".aws",
        ".ssh",
        ".gnupg",
        ".kube",
        ".docker",
        "secrets",
        "credentials",
    }
)

SENSITIVE_FILENAMES = frozenset(
    {
        ".npmrc",
        ".pypirc",
        ".git-credentials",
        ".netrc",
        ".vault-token",
        ".terraformrc",
        "terraform.rc",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
        "known_hosts",
        "authorized_keys",
        "credentials",
        "secrets",
        "secrets.json",
        "secret.json",
        "service-account.json",
        "serviceaccount.json",
    }
)

SENSITIVE_SUFFIXES = frozenset(
    {
        ".pem",
        ".key",
        ".p12",
        ".pfx",
        ".jks",
        ".keystore",
        ".mobileprovision",
    }
)

# These names are treated as secrets even when they appear in otherwise normal
# source files. Filename matching is case-insensitive.
_SECRET_ASSIGNMENT_PATTERN = re.compile(
    r"(?ix)"
    r"(?P<key>[\"']?(?:"
    r"password|passwd|secret|token|api[_-]?key|access[_-]?key|"
    r"access[_-]?token|refresh[_-]?token|client[_-]?secret|"
    r"private[_-]?key|aws_secret_access_key|"
    r"aws_session_token|github_token|gh_token|credential"
    r")[\"']?\s*[:=]\s*)"
    r"(?P<value>\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;#}\]]+)"
)

_PRIVATE_KEY_BLOCK_PATTERN = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?"
    r"-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)

_AUTHORIZATION_PATTERN = re.compile(
    r"(?i)(?P<key>authorization\s*[:=]\s*)"
    r"(?:(?:Bearer|Basic)\s+)?"
    r"(?:\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;#}\]]+)"
)

_BEARER_TOKEN_PATTERN = re.compile(
    r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"
)

_TOKEN_PATTERNS = (
    # AWS access-key identifiers (the identifier itself is sensitive metadata).
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    # GitHub classic and fine-grained token formats.
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    # Slack token formats.
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
)


def is_sensitive_path(path: str | PurePath) -> bool:
    """Return True when a relative repository path should not be exposed.

    The caller should pass a path relative to the configured repository root.
    The function is case-insensitive and checks every path component.
    """

    candidate = Path(path)
    parts = tuple(part.casefold() for part in candidate.parts if part not in ("", "."))
    filename = candidate.name.casefold()

    if any(part in SENSITIVE_DIRECTORY_NAMES for part in parts):
        return True

    if filename in SENSITIVE_FILENAMES:
        return True

    # Block .env, .env.local, .env.production, .env.* and similarly named files.
    if filename.startswith(".env"):
        return True

    if candidate.suffix.casefold() in SENSITIVE_SUFFIXES:
        return True

    if filename.endswith((".tfstate", ".tfstate.backup")):
        return True

    return False


def redact_sensitive_text(content: str) -> str:
    """Best-effort masking of common secret values in text.

    This does not detect every secret type or arbitrary high-entropy value.
    It should be combined with repository policy, secret scanning, and
    conservative provider/data-sharing rules.
    """

    if not isinstance(content, str) or not content:
        return content

    # Multiline private-key blocks must be removed before line-level patterns.
    redacted = _PRIVATE_KEY_BLOCK_PATTERN.sub("[REDACTED PRIVATE KEY]", content)
    redacted = _AUTHORIZATION_PATTERN.sub(
        lambda match: f'{match.group("key")}"[REDACTED]"',
        redacted,
    )

    def replace_assignment(match: re.Match[str]) -> str:
        return f'{match.group("key")}"[REDACTED]"'

    redacted = _SECRET_ASSIGNMENT_PATTERN.sub(replace_assignment, redacted)
    redacted = _BEARER_TOKEN_PATTERN.sub("Bearer [REDACTED]", redacted)

    for pattern in _TOKEN_PATTERNS:
        redacted = pattern.sub("[REDACTED TOKEN]", redacted)

    return redacted
