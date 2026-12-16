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
TAG_CHARACTERS = dict.fromkeys(range(0xE0000, 0xE0080))
SPACED_LETTERS = re.compile(r"(?<![A-Za-z])[A-Za-z](?:\s+[A-Za-z]){2,}(?![A-Za-z])")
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
    raw = (
        unicodedata.normalize("NFKC", raw)
        .translate(ZERO_WIDTH)
        .translate(BIDI)
        .translate(TAG_CHARACTERS)
    )
    raw = raw.translate(HOMOGLYPHS)
    raw = SPACED_LETTERS.sub(lambda match: re.sub(r"\s+", "", match.group()), raw)
    collapsed = re.sub(r"\s+", " ", raw).strip()
    return collapsed, truncated


def _add_decoded(
    candidate: str,
    source: str,
    seen: set[str],
    candidates: set[str],
    frontier: list[str],
) -> None:
    """Keep decoded views bounded and enqueue each view at most once."""
    if candidate == source or len(candidate.encode("utf-8", "replace")) > MAX_DECODED_BYTES:
        return
    candidates.add(candidate)
    if candidate not in seen:
        seen.add(candidate)
        frontier.append(candidate)


def decode_bounded(text: str, depth: int = 2) -> tuple[str, ...]:
    """Return bounded base64, URL, hex, and ROT13 decoded candidates."""
    candidates: set[str] = set()
    seen = {text}
    frontier = [text]
    for _ in range(depth):
        next_frontier: list[str] = []
        for view in frontier:
            if len(view.encode("utf-8", "replace")) > MAX_DECODED_BYTES:
                continue
            try:
                url_decoded = unquote(view)
                if url_decoded != view:
                    _add_decoded(url_decoded, view, seen, candidates, next_frontier)
            except (UnicodeError, ValueError):
                pass
            compact = "".join(view.split())
            if 16 <= len(compact) <= 8192:
                try:
                    padded = compact + "=" * (-len(compact) % 4)
                    decoded = base64.b64decode(padded, validate=True).decode("utf-8", "strict")
                    if decoded:
                        _add_decoded(
                            decoded[:MAX_DECODED_BYTES],
                            view,
                            seen,
                            candidates,
                            next_frontier,
                        )
                except (binascii.Error, UnicodeDecodeError, ValueError):
                    pass
            if re.fullmatch(r"[0-9a-fA-F]+", compact) and len(compact) >= 16:
                try:
                    decoded = bytes.fromhex(compact).decode("utf-8", "strict")
                    _add_decoded(decoded[:MAX_DECODED_BYTES], view, seen, candidates, next_frontier)
                except (UnicodeDecodeError, ValueError):
                    pass
            rot13 = view.translate(
                str.maketrans(
                    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
                    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM",
                )
            )
            if rot13 != view:
                _add_decoded(rot13, view, seen, candidates, next_frontier)
        frontier = next_frontier
    return tuple(sorted(candidates))


def normalize(context: object) -> Normalized:
    """Normalize a context object or text and return decoded views."""
    text = context.context_text if hasattr(context, "context_text") else context
    arguments = getattr(context, "arguments", {})
    parts = [str(text), *(str(value) for value in arguments.values())]
    combined = " ".join(parts)
    normalized, truncated = normalize_text(combined)
    decoded_items = (normalize_text(item)[0] for item in decode_bounded(normalized))
    decoded = tuple(item for item in decoded_items if item)
    return Normalized(normalized, normalized.lower(), decoded, truncated)
