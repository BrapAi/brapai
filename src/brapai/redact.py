"""Deterministic secret redaction for durable records."""

import hashlib
import re
from collections.abc import Mapping

SECRET_REPLACEMENT = re.compile(
    r"(?i)(?:api[_-]?key|apikey|password|passwd|pwd|token|bearer)"
    r"(?P<separator>\s*[=:]\s*)(?P<secret>[^\s,&]+)"
)
PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----.*?"
    r"-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
    re.DOTALL,
)
HIGH_ENTROPY_RE = re.compile(r"\b[A-Za-z0-9+/]{32,}={0,2}\b")


def _replacement(kind: str, secret: str) -> str:
    """Build a correlated, non-reversible redaction marker."""
    digest = hashlib.sha256(secret.encode("utf-8")).hexdigest()[:8]
    return f"[REDACTED:{kind}:{digest}]"


def redact_text(text: str) -> str:
    """Replace secret values and private keys in text."""
    text = PRIVATE_KEY_RE.sub(lambda match: _replacement("private-key", match.group(0)), text)

    def replace_named(match: re.Match[str]) -> str:
        kind = "secret"
        prefix = match.group(0).lower()
        if "password" in prefix or "passwd" in prefix or "pwd" in prefix:
            kind = "password"
        elif "token" in prefix or "bearer" in prefix:
            kind = "token"
        elif "api" in prefix or "apikey" in prefix:
            kind = "api-key"
        secret = match.group("secret")
        return kind + match.group("separator") + _replacement(kind, secret)

    text = SECRET_REPLACEMENT.sub(replace_named, text)
    text = HIGH_ENTROPY_RE.sub(lambda match: _replacement("high-entropy", match.group(0)), text)
    return text


def redact(value: object) -> object:
    """Recursively redact strings and JSON-compatible containers."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact(item) for item in value)
    if isinstance(value, Mapping):
        return {str(key): redact(item) for key, item in value.items()}
    return value


def redact_secrets(text: str) -> str:
    """Public alias for text secret redaction."""
    return redact_text(text)
