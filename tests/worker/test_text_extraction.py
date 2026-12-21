"""W-09: PDF extraction in a child process with limits."""

import sys

import pytest

from app.domain.profiles import PDF, TEXT
from app.processing.errors import ProcessingFailure
from app.processing.text_extraction import (
    ChildTarget,
    PdfLimits,
    extract_pdf_text,
    extract_text,
)
from tests.worker.pdfs import (
    blank_pdf,
    crash_target,
    encrypted_pdf,
    memory_hog_target,
    slow_target,
    text_pdf,
)

LIMITS = PdfLimits(max_pages=3, timeout_seconds=20, memory_mb=512)


def code_of(content: bytes, limits: PdfLimits = LIMITS, target: ChildTarget | None = None) -> str:
    with pytest.raises(ProcessingFailure) as excinfo:
        extract_pdf_text(content, limits, target=target)
    assert excinfo.value.retryable is False
    return excinfo.value.code


def test_w09_text_pdf_is_extracted() -> None:
    text = extract_text(text_pdf(["Invoice 2026-001", "Total 110.00 EUR"]), PDF, LIMITS)
    assert "Invoice 2026-001" in text
    assert "Total 110.00 EUR" in text


def test_w09_text_file_drops_bom() -> None:
    assert extract_text("\ufeffHola".encode(), TEXT, LIMITS) == "Hola"


def test_w09_encrypted_pdf() -> None:
    assert code_of(encrypted_pdf()) == "PDF_UNREADABLE"


def test_w09_corrupt_pdf() -> None:
    assert code_of(b"%PDF-1.7\nthis is not a pdf body") == "PDF_UNREADABLE"


def test_w09_too_many_pages() -> None:
    assert code_of(blank_pdf(4)) == "PDF_TOO_MANY_PAGES"
    assert extract_pdf_text(blank_pdf(3), LIMITS).strip() == ""  # at the limit: accepted


def test_w09_timeout_kills_the_child() -> None:
    limits = PdfLimits(max_pages=3, timeout_seconds=2, memory_mb=512)
    assert code_of(text_pdf(["x"]), limits, target=slow_target) == "EXTRACTION_TIMEOUT"


@pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_AS is applied on Linux only")
def test_w09_memory_limit() -> None:
    limits = PdfLimits(max_pages=3, timeout_seconds=20, memory_mb=256)
    assert code_of(text_pdf(["x"]), limits, target=memory_hog_target) == (
        "EXTRACTION_RESOURCE_LIMIT"
    )


def test_w09_child_crash() -> None:
    assert code_of(text_pdf(["x"]), target=crash_target) == "EXTRACTION_RESOURCE_LIMIT"
