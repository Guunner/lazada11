"""LazOP canonical parameter signing and API path validation."""

import hashlib
import hmac
import json
from collections.abc import Mapping

from .errors import ConfigurationError


def validate_api_path(path: str) -> str:
    """Return a safe Lazada API path or reject host/path escape attempts."""
    if not path.startswith("/") or path.startswith("//"):
        raise ConfigurationError("API path must be an absolute Lazada path")
    if "://" in path or "\\" in path or ".." in path:
        raise ConfigurationError("Unsafe API path")
    if "?" in path or "#" in path:
        raise ConfigurationError("API path must not contain query or fragment data")
    if any(ord(char) < 32 or ord(char) == 127 for char in path):
        raise ConfigurationError("API path contains control characters")
    return path


def stringify_value(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (Mapping, list, tuple, bool)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def sign_request(path: str, params: Mapping[str, object], app_secret: str) -> str:
    """Generate the uppercase LazOP HMAC-SHA256 signature."""
    safe_path = validate_api_path(path)
    canonical = safe_path + "".join(
        f"{key}{stringify_value(params[key])}" for key in sorted(params) if params[key] is not None
    )
    return (
        hmac.new(
            app_secret.encode("utf-8"),
            canonical.encode("utf-8"),
            hashlib.sha256,
        )
        .hexdigest()
        .upper()
    )
