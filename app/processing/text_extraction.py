"""Text extraction from stored files.

PDFs are parsed in a separate process with a time limit, a memory limit
(Linux) and a page limit, so a malicious or pathological PDF cannot block or
exhaust the worker (design G-1). pypdf additionally enforces its own
decompression limits (LimitReachedError).
"""

import io
import multiprocessing
import sys
from collections.abc import Callable
from dataclasses import dataclass
from multiprocessing.connection import Connection

from app.domain.profiles import PDF, TEXT
from app.processing.errors import ProcessingFailure, ingestion_failure

MIB = 1024 * 1024

# Child-to-parent protocol: ("ok", text) or ("error", code).
ChildResult = tuple[str, str]
ChildTarget = Callable[[bytes, int, Connection], None]


@dataclass(frozen=True, slots=True)
class PdfLimits:
    max_pages: int
    timeout_seconds: float
    memory_mb: int


ERROR_MESSAGES = {
    "PDF_UNREADABLE": "The PDF is damaged, encrypted or not readable.",
    "PDF_TOO_MANY_PAGES": "The PDF has more pages than allowed.",
    "EXTRACTION_TIMEOUT": "Text extraction took longer than allowed.",
    "EXTRACTION_RESOURCE_LIMIT": "Text extraction exceeded its resource limits.",
}


def extract_text(content: bytes, mime_type: str, limits: PdfLimits) -> str:
    if mime_type == TEXT:
        try:
            return content.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ingestion_failure(
                "TEXT_UNREADABLE", "The text file is not valid UTF-8."
            ) from None
    if mime_type == PDF:
        return extract_pdf_text(content, limits)
    raise ingestion_failure("UNSUPPORTED_FILE_TYPE", "The stored file type is not supported.")


def extract_pdf_text(
    content: bytes, limits: PdfLimits, *, target: ChildTarget | None = None
) -> str:
    """Run ``target`` (the pypdf parser by default) in a child process with limits."""
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_run_child,
        args=(target or _parse_pdf, content, limits.max_pages, limits.memory_mb, sender),
        daemon=True,
    )
    process.start()
    sender.close()
    try:
        if not receiver.poll(limits.timeout_seconds):
            raise _failure("EXTRACTION_TIMEOUT")
        try:
            status, value = receiver.recv()
        except EOFError:
            # The child died without answering (e.g. killed by the OS for memory).
            raise _failure("EXTRACTION_RESOURCE_LIMIT") from None
    finally:
        receiver.close()
        if process.is_alive():
            process.kill()
        process.join(timeout=5)
    if status == "ok" and isinstance(value, str):
        return value
    raise _failure(str(value))


def _failure(code: str) -> ProcessingFailure:
    return ingestion_failure(code, ERROR_MESSAGES.get(code, ERROR_MESSAGES["PDF_UNREADABLE"]))


def _run_child(
    target: ChildTarget, content: bytes, max_pages: int, memory_mb: int, conn: Connection
) -> None:
    """Child entry point: apply the memory limit, then parse."""
    if sys.platform == "linux":
        import resource

        limit = memory_mb * MIB
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    try:
        target(content, max_pages, conn)
    except MemoryError:
        conn.send(("error", "EXTRACTION_RESOURCE_LIMIT"))
    except Exception:
        conn.send(("error", "PDF_UNREADABLE"))
    finally:
        conn.close()


def _parse_pdf(content: bytes, max_pages: int, conn: Connection) -> None:
    from pypdf import PdfReader
    from pypdf.errors import LimitReachedError

    try:
        reader = PdfReader(io.BytesIO(content))
        # Owner-password-only PDFs open with an empty user password.
        if reader.is_encrypted and not reader.decrypt(""):
            conn.send(("error", "PDF_UNREADABLE"))
            return
        if len(reader.pages) > max_pages:
            conn.send(("error", "PDF_TOO_MANY_PAGES"))
            return
        text = "\n\n".join(page.extract_text() or "" for page in reader.pages)
    except LimitReachedError:
        conn.send(("error", "EXTRACTION_RESOURCE_LIMIT"))
        return
    conn.send(("ok", text))
