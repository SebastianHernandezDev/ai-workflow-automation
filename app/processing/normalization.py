"""Text normalization applied before extraction (design G-2)."""

import re
import unicodedata

from app.processing.errors import ingestion_failure

_KEEP_CONTROLS = {"\n", "\t"}
_HORIZONTAL_SPACE = re.compile(r"[ \t]+")
_BLANK_LINES = re.compile(r"\n{3,}")


def normalize_text(text: str) -> str:
    """NFC, unified newlines, no control or invisible format characters, tidy spaces."""
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Cc = control characters; Cf = invisible format characters (zero-width
    # spaces, bidi overrides), a known way to hide prompt-injection text.
    text = "".join(
        ch for ch in text if ch in _KEEP_CONTROLS or unicodedata.category(ch) not in ("Cc", "Cf")
    )
    lines = [_HORIZONTAL_SPACE.sub(" ", line).rstrip() for line in text.split("\n")]
    text = _BLANK_LINES.sub("\n\n", "\n".join(lines))
    return text.strip()


def checked_normalized_text(text: str, max_chars: int) -> str:
    normalized = normalize_text(text)
    if not normalized:
        raise ingestion_failure("EMPTY_DOCUMENT", "The document contains no extractable text.")
    if len(normalized) > max_chars:
        raise ingestion_failure(
            "TEXT_TOO_LONG", f"The document text exceeds {max_chars} characters."
        )
    return normalized
