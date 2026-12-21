"""Unit tests for content-based file checks and name sanitizing."""

import io

import pytest

from app.core.errors import EmptyFileError, FileTooLargeError, UnsupportedFileTypeError
from app.processing.file_checks import detect_type, read_limited, sanitize_filename


def test_read_limited_accepts_exact_limit() -> None:
    assert read_limited(io.BytesIO(b"abcd"), 4) == b"abcd"


def test_read_limited_rejects_over_limit_and_empty() -> None:
    with pytest.raises(FileTooLargeError):
        read_limited(io.BytesIO(b"abcde"), 4)
    with pytest.raises(EmptyFileError):
        read_limited(io.BytesIO(b""), 4)


@pytest.mark.parametrize(
    ("content", "mime_type"),
    [
        (b"%PDF-1.4 ...", "application/pdf"),
        ("Factura nº 1 — total 10,00 €".encode(), "text/plain"),
        (b"\xef\xbb\xbfBOM text", "text/plain"),
    ],
)
def test_detect_type(content: bytes, mime_type: str) -> None:
    assert detect_type(content).mime_type == mime_type


@pytest.mark.parametrize("content", [b"text\x00with nul", b"\x89PNG\r\n\x1a\n", b"\xc3\x28"])
def test_detect_type_rejects(content: bytes) -> None:
    with pytest.raises(UnsupportedFileTypeError):
        detect_type(content)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (None, "upload"),
        ("", "upload"),
        ("C:\\Users\\me\\invoice.pdf", "invoice.pdf"),
        ("../../etc/passwd", "passwd"),
        ("..", "upload"),
        (".hidden", "hidden"),
        ("in\u202evoice\x07.txt", "invoice.txt"),
        ("a" * 300 + ".txt", "a" * 255),
    ],
)
def test_sanitize_filename(name: str | None, expected: str) -> None:
    assert sanitize_filename(name) == expected
