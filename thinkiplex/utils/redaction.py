"""Secret, cookie, and sensitive header redaction utilities."""

from __future__ import annotations

import logging
import os
import re
from typing import Dict, Iterable, Mapping, Optional, Sequence

REDACTED = "[REDACTED]"

SENSITIVE_HEADER_NAMES = frozenset(
    {
        "authorization",
        "cookie",
        "proxy-authorization",
        "set-cookie",
        "x-api-key",
        "x-auth-token",
        "x-thinkific-client-date",
    }
)

_SENSITIVE_HEADER_SUBSTRINGS = (
    "cookie",
    "authorization",
    "api-key",
    "apikey",
    "token",
    "secret",
    "client-date",
)

_URL_USERINFO_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s@]+)@")
_HEADER_LINE_RE = re.compile(
    r"(?im)^(\s*(?:cookie|set-cookie|authorization|proxy-authorization|x-api-key|x-auth-token|x-thinkific-client-date)\s*:\s*)([^\r\n]+)"
)
_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)([A-Za-z0-9._~+/=-]{6,})")
_ANTHROPIC_KEY_RE = re.compile(r"\bsk-ant-[A-Za-z0-9_-]{8,}\b")
_ENV_ASSIGN_RE = re.compile(
    r"(?im)(\b(?:COOKIE_DATA|CLIENT_DATE|ANTHROPIC_API_KEY|ASSEMBLYAI_API_KEY|cookie_data|client_date)\s*[:=]\s*)([^\r\n]+)"
)


def redact_secret(value: Optional[str]) -> str:
    """Return an empty string for unset secrets or a fixed placeholder otherwise."""
    if not value:
        return ""
    return REDACTED


def is_sensitive_header_name(name: str) -> bool:
    """Return True if an HTTP header name carries credentials or session data."""
    normalized = name.strip().lower()
    if normalized in SENSITIVE_HEADER_NAMES:
        return True
    return any(token in normalized for token in _SENSITIVE_HEADER_SUBSTRINGS)


def redact_headers(headers: Mapping[str, str]) -> Dict[str, str]:
    """Return a copy of headers with all sensitive header values redacted."""
    redacted: Dict[str, str] = {}
    for key, value in headers.items():
        if is_sensitive_header_name(key):
            redacted[key] = REDACTED
        else:
            redacted[key] = value
    return redacted


def redact_text(text: str, *, secrets: Iterable[str] = ()) -> str:
    """Redact explicit secrets and common credential patterns from text.

    Single-pass explicit secret replacement followed by structured pattern
    redaction ensures idempotency and prevents secret fragments from leaking.
    """
    result = str(text)

    explicit = sorted(
        {str(secret) for secret in secrets if secret and str(secret) != REDACTED},
        key=len,
        reverse=True,
    )
    if explicit:
        secret_pattern = re.compile("|".join(re.escape(secret) for secret in explicit))
        result = secret_pattern.sub(REDACTED, result)

    result = _URL_USERINFO_RE.sub(rf"\1{REDACTED}@", result)
    result = _HEADER_LINE_RE.sub(rf"\1{REDACTED}", result)
    result = _BEARER_RE.sub(rf"\1{REDACTED}", result)
    result = _ANTHROPIC_KEY_RE.sub(REDACTED, result)
    result = _ENV_ASSIGN_RE.sub(rf"\1{REDACTED}", result)
    return result


class SecretRedactingFilter(logging.Filter):
    """Logging filter that strips cookies, API keys, and auth headers."""

    def __init__(self, secrets: Sequence[str] = ()) -> None:
        super().__init__()
        self._secrets = tuple(s for s in secrets if s)

    def _active_secrets(self) -> tuple[str, ...]:
        env_secrets = tuple(
            val
            for env_name in (
                "COOKIE_DATA",
                "CLIENT_DATE",
                "ANTHROPIC_API_KEY",
                "ASSEMBLYAI_API_KEY",
            )
            if (val := os.environ.get(env_name))
        )
        return self._secrets + env_secrets

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        record.msg = redact_text(rendered, secrets=self._active_secrets())
        record.args = ()
        return True
