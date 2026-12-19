"""Guardrail: keep secrets and config values out of LLM input.

Call prepare_llm_text() before sending any text to an LLM. It raises
SecretLeakError when it finds a token, API key, password line or a known
secret value. The caller must then ask the user for permission. Only pass
approved=True after the user says yes.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

REDACTED = "[REDACTED]"

SECRET_PATTERNS = (
    # Telegram bot token: 123456789:AA...
    re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b"),
    # Hugging Face, OpenAI, Anthropic, xAI, Groq keys.
    re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bxai-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"),
    # KEY=value lines where the key name looks like a secret.
    re.compile(
        r"(?i)\b[A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|"
        r"BEARER|PRIVATE[_-]?KEY)[A-Z0-9_]*\s*[=:]\s*\S+"
    ),
)


class SecretLeakError(RuntimeError):
    """Raised when text for an LLM looks like it holds a secret."""


def find_secrets(text: str, secret_values: Iterable[str] = ()) -> list[str]:
    """Return the secret pieces found in text. Empty list means clean."""
    hits: list[str] = []
    for pattern in SECRET_PATTERNS:
        for match in pattern.finditer(text):
            value = match.group(0)
            if value not in hits:
                hits.append(value)
    for secret in secret_values:
        if secret and len(secret) >= 6 and secret in text and secret not in hits:
            hits.append(secret)
    return hits


def redact_secrets(text: str, secret_values: Iterable[str] = ()) -> str:
    """Replace every secret in text with [REDACTED]."""
    result = text
    for secret in secret_values:
        if secret and len(secret) >= 6:
            result = result.replace(secret, REDACTED)
    for pattern in SECRET_PATTERNS:
        result = pattern.sub(REDACTED, result)
    return result


def prepare_llm_text(
    text: str,
    *,
    secret_values: Iterable[str] = (),
    approved: bool = False,
) -> str:
    """Check text before an LLM call. Raise if a secret is found.

    When approved is False (default), any secret raises SecretLeakError.
    Ask the user for permission first, then call again with approved=True.
    """
    hits = find_secrets(text, secret_values)
    if hits and not approved:
        raise SecretLeakError(
            "Blocked: text for the LLM contains a secret or config value "
            f"({len(hits)} match(es)). Ask the user for permission first, "
            "or remove the secret before sending."
        )
    return text
