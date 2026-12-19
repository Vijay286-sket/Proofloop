"""Recursive secret redaction and payload-size bounding for trace/config data."""

import json
import re
from typing import Any

REDACTED_VALUE = "[REDACTED]"

_SUBSTRING_SECRET_MARKERS: tuple[str, ...] = (
    "password",
    "passwd",
    "secret",
    "api_key",
    "apikey",
    "authorization",
    "auth_header",
    "credential",
    "private_key",
    "access_key",
    "connection_string",
)
_EXACT_SECRET_KEYS: frozenset[str] = frozenset(
    {"token", "cookie", "cookies", "dsn", "session_id", "jwt"}
)
_SECRET_SUFFIXES: tuple[str, ...] = (
    "_token",
    "_cookie",
    "_dsn",
)
_BEARER_PATTERN = re.compile(r"(?i)\bbearer\s+[a-z0-9\-._~+/]+=*")
_URL_CREDS_PATTERN = re.compile(r"://[^/\s:@]+:[^/\s@]+@")
_KV_SECRET_PATTERN = re.compile(
    r"(?i)\b(password|passwd|secret|api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token)\s*[:=]\s*\S+"
)


def _is_secret_key(key: str) -> bool:
    normalized = key.strip().lower().replace("-", "_")
    if any(marker in normalized for marker in _SUBSTRING_SECRET_MARKERS):
        return True
    if normalized in _EXACT_SECRET_KEYS:
        return True
    return normalized.endswith(_SECRET_SUFFIXES)


def sanitize_error_message(message: str) -> str:
    """Redact bearer tokens, URL credentials, and key=value secrets in error strings."""
    cleaned = _BEARER_PATTERN.sub("Bearer [REDACTED]", message)
    cleaned = _URL_CREDS_PATTERN.sub("://[REDACTED]@", cleaned)
    return _KV_SECRET_PATTERN.sub(r"\1=[REDACTED]", cleaned)


def redact_sensitive_data(value: Any, *, _depth: int = 0) -> Any:
    """Recursively redact secret-like keys and bearer tokens without mutating inputs."""
    if _depth > 20:
        return "[MAX_DEPTH_EXCEEDED]"

    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_secret_key(key_str):
                sanitized[key_str] = REDACTED_VALUE
            else:
                sanitized[key_str] = redact_sensitive_data(v, _depth=_depth + 1)
        return sanitized

    if isinstance(value, list):
        return [redact_sensitive_data(item, _depth=_depth + 1) for item in value]

    if isinstance(value, tuple):
        return [redact_sensitive_data(item, _depth=_depth + 1) for item in value]

    if isinstance(value, str):
        return sanitize_error_message(value)

    if isinstance(value, (int, float, bool)) or value is None:
        return value

    return str(value)


def sanitize_trace_payload(
    payload: dict[str, Any],
    *,
    max_bytes: int = 32768,
) -> dict[str, Any]:
    """Redact secrets and enforce a serialized UTF-8 byte-size bound on trace payloads."""
    redacted = redact_sensitive_data(payload)
    if not isinstance(redacted, dict):
        redacted = {"value": redacted}

    encoded = json.dumps(redacted, default=str).encode("utf-8")
    if len(encoded) <= max_bytes:
        return redacted

    preview = encoded[: max(128, max_bytes // 2)].decode("utf-8", errors="ignore")
    return {
        "_truncated": True,
        "original_bytes": len(encoded),
        "max_bytes": max_bytes,
        "preview": preview,
    }
