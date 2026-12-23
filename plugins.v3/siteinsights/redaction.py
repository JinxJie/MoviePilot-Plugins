"""Redact credentials from SiteInsights notifications, errors and logs."""

from __future__ import annotations

import re

REDACTED = "[已脱敏]"

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Header-like values: Cookie: a=b; c=d / Authorization: Bearer ...
    (
        re.compile(r"(?i)\b(cookie|set-cookie)\s*[:=]\s*[^\r\n]+"),
        rf"\1={REDACTED}",
    ),
    (
        re.compile(r"(?i)\b(authorization)\s*[:=]\s*[^\r\n]+"),
        rf"\1={REDACTED}",
    ),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|apikey|access[_-]?token|refresh[_-]?token|token|password|passwd|secret)\s*[:=]\s*[^\s,;，；]+"
        ),
        rf"\1={REDACTED}",
    ),
    (
        re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"),
        f"Bearer {REDACTED}",
    ),
    # Query parameters carrying secrets: ?token=... / &api_key=...
    (
        re.compile(
            r"(?i)([?&](?:token|api[_-]?key|apikey|auth|key|cookie|password)=)[^&\s#]+"
        ),
        rf"\1{REDACTED}",
    ),
    # Credentials embedded in URLs: https://user:pass@host
    (
        re.compile(r"(?i)\b(https?://)[^/\s:@]+:[^/\s@]+@"),
        rf"\1{REDACTED}@",
    ),
    # JWT-shaped tokens
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
        REDACTED,
    ),
)


def redact_sensitive_text(value: object) -> str:
    """Return text with common credential shapes masked; safe for any input."""
    text = "" if value is None else str(value)
    if not text:
        return text
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text
