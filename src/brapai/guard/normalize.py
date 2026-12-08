"""Input normalization and bounded decoding."""

import base64
import binascii
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import unquote

MAX_FIELD_BYTES = 256 * 1024
MAX_DECODED_BYTES = 64 * 1024
ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"))
BIDI = dict.fromkeys(map(ord, "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"))
HOMOGLYPHS = str.maketrans(
    {
        "а": "a",
        "е": "e",
        "і": "i",
        "о": "o",
        "р": "p",
        "с": "c",
        "х": "x",
        "Α": "a",
        "Β": "b",
        "Ε": "e",
        "Ζ": "z",
        "Η": "h",
        "Ι": "i",
        "Κ": "k",
        "Μ": "m",
        "Ν": "n",
        "Ο": "o",
        "Ρ": "p",
        "Τ": "t",
        "Υ": "y",
        "Χ": "x",
        "０": "0",
        "１": "1",
        "２": "2",
        "３": "3",
        "４": "4",
        "５": "5",
        "＠": "@",
        "．": ".",
        "／": "/",
    }
)


@dataclass(frozen=True, slots=True)
class Normalized:
    """Normalized original text and bounded decoded views."""

    text: str
    lower: str
    decoded: tuple[str, ...]
    truncated: bool


def normalize_text(text: object, max_bytes: int = MAX_FIELD_BYTES) -> tuple[str, bool]:
    """Normalize one field and report whether its analysis input was truncated."""
    raw = str(text)
    encoded = raw.encode("utf-8", "replace")
    truncated = len(encoded) > max_bytes
    raw = encoded[:max_bytes].decode("utf-8", "replace")
    raw = unicodedata.normalize("NFKC", raw).translate(ZERO_WIDTH).translate(BIDI)
    raw = raw.translate(HOMOGLYPHS)
    collapsed = re.sub(r"\s+", " ", raw).strip()
    return collapsed, truncated


def decode_bounded(text: str, depth: int = 2) -> tuple[str, ...]:
    """Return bounded base64, URL, hex, and ROT13 decoded candidates."""
    candidates: set[str] = set()
    views = [text]
    for _ in range(depth):
        for view in tuple(views):
            if len(view.encode("utf-8", "replace")) > MAX_DECODED_BYTES:
                continue
            try:
                url_decoded = unquote(view)
                if url_decoded != view:
                    candidates.add(url_decoded)
                    views.append(url_decoded)
            except (UnicodeError, ValueError):
                pass
            compact = "".join(view.split())
            if 16 <= len(compact) <= 8192:
                try:
                    padded = compact + "=" * (-len(compact) % 4)
                    decoded = base64.b64decode(padded, validate=True).decode("utf-8", "strict")
                    if decoded:
                        candidates.add(decoded[:MAX_DECODED_BYTES])
                except (binascii.Error, UnicodeDecodeError, ValueError):
                    pass
            if re.fullmatch(r"[0-9a-fA-F]+", compact) and len(compact) >= 16:
                try:
                    decoded = bytes.fromhex(compact).decode("utf-8", "strict")
                    candidates.add(decoded[:MAX_DECODED_BYTES])
                except (UnicodeDecodeError, ValueError):
                    pass
            rot13 = view.translate(
                str.maketrans(
                    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
                    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM",
                )
            )
            if rot13 != view:
                candidates.add(rot13)
    return tuple(sorted(candidates))


def normalize(context: object) -> Normalized:
    """Normalize a context object or text and return decoded views."""
    text = context.context_text if hasattr(context, "context_text") else context
    arguments = getattr(context, "arguments", {})
    parts = [str(text), *(str(value) for value in arguments.values())]
    combined = " ".join(parts)
    normalized, truncated = normalize_text(combined)
    decoded = tuple(
        normalize_text(item)[0] for item in decode_bounded(normalized) if normalize_text(item)[0]
    )
    return Normalized(normalized, normalized.lower(), decoded, truncated)
