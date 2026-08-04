"""Non-mutating secret redaction for diagnostics and structured values."""

import json
import re
from collections.abc import Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SENSITIVE_KEYS = frozenset(
    {
        "app_secret",
        "access_token",
        "refresh_token",
        "sign",
        "code",
        "authorization",
    }
)
REDACTED = "***"
_SENSITIVE_ASSIGNMENT = re.compile(
    r"\b(app_secret|access_token|refresh_token|sign|code|authorization)\b"
    r"(\s*[=:]\s*)"
    r"(?:Bearer\s+[^\s,;&]+|\"[^\"]*\"|'[^']*'|[^\s,;&]+)",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://[^\s]+", re.IGNORECASE)


def redact_url(value: str) -> str:
    """Redact sensitive query fields without changing the URL destination."""

    parsed = urlsplit(value)
    query = urlencode(
        [
            (key, REDACTED if key.lower() in SENSITIVE_KEYS else item)
            for key, item in parse_qsl(parsed.query, keep_blank_values=True)
        ]
    )
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, parsed.fragment))


def redact(value: object) -> object:
    """Return a recursively sanitized copy of a supported structured value."""

    if isinstance(value, Mapping):
        return {
            key: REDACTED if str(key).lower() in SENSITIVE_KEYS else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact(item) for item in value)
    if isinstance(value, str) and value.startswith(("http://", "https://")):
        return redact_url(value)
    return value


def redact_text(value: object, *, limit: int = 1000) -> str:
    """Render redacted diagnostic context within a strict character budget."""

    if limit < 4:
        raise ValueError("limit must be at least 4")
    rendered = json.dumps(redact(value), ensure_ascii=False, default=str)
    if len(rendered) <= limit:
        return rendered
    return rendered[: limit - 3] + "..."


def redact_message(
    value: str,
    *,
    known_secrets: tuple[str, ...] = (),
    limit: int = 1000,
) -> str:
    """Sanitize bounded free-form diagnostic text and known credential values."""

    if limit < 4:
        raise ValueError("limit must be at least 4")
    rendered = _URL.sub(lambda match: redact_url(match.group(0)), value)
    rendered = _SENSITIVE_ASSIGNMENT.sub(
        lambda match: f"{match.group(1)}{match.group(2)}{REDACTED}", rendered
    )
    for secret in sorted((item for item in known_secrets if item), key=len, reverse=True):
        rendered = rendered.replace(secret, REDACTED)
    if len(rendered) <= limit:
        return rendered
    return rendered[: limit - 3] + "..."
