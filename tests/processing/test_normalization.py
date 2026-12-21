"""W-10: normalization rules (design G-2)."""

import pytest

from app.processing.errors import ProcessingFailure
from app.processing.normalization import checked_normalized_text, normalize_text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Cafe\u0301", "Café"),  # NFC: combining accent composed
        ("a\r\nb\rc", "a\nb\nc"),  # newlines unified
        ("a\x00b\x07c\x1bd", "abcd"),  # control characters removed
        ("tab\tkept", "tab kept"),  # tabs collapsed like spaces
        ("in\u200bvisible\u202eRTL\ufeff", "invisibleRTL"),  # Cf removed
        ("a    b \t c", "a b c"),
        ("line   \nnext", "line\nnext"),  # trailing spaces removed
        ("a\n\n\n\n\nb", "a\n\nb"),  # at most one blank line
        ("  \n\n text \n\n ", "text"),
        ("m² ﬁnal", "m² ﬁnal"),  # no NFKC: symbols and ligatures kept
    ],
)
def test_w10_normalize_text(raw: str, expected: str) -> None:
    assert normalize_text(raw) == expected


@pytest.mark.parametrize("raw", ["", "   \n\t\n ", "\u200b\u200b", "\x00\x01"])
def test_w10_empty_after_normalization(raw: str) -> None:
    with pytest.raises(ProcessingFailure) as excinfo:
        checked_normalized_text(raw, max_chars=100)
    assert (excinfo.value.code, excinfo.value.retryable) == ("EMPTY_DOCUMENT", False)


def test_w10_text_too_long() -> None:
    assert checked_normalized_text("x" * 10, max_chars=10) == "x" * 10
    with pytest.raises(ProcessingFailure) as excinfo:
        checked_normalized_text("x" * 11, max_chars=10)
    assert excinfo.value.code == "TEXT_TOO_LONG"
