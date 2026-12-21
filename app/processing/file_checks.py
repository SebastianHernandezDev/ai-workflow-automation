"""Checks applied to an uploaded file before it is stored.

The type is decided by the content, never by the file extension or the
Content-Type sent by the client. Text extraction, page limits and
normalization belong to the processing stage (stage 6).
"""

import unicodedata
from dataclasses import dataclass
from typing import BinaryIO

from app.core.errors import EmptyFileError, FileTooLargeError, UnsupportedFileTypeError
from app.domain.profiles import PDF, TEXT

CHUNK_SIZE = 64 * 1024
MAX_FILENAME_LENGTH = 255
FALLBACK_FILENAME = "upload"


@dataclass(frozen=True, slots=True)
class DetectedType:
    mime_type: str
    extension: str


def read_limited(stream: BinaryIO, max_bytes: int) -> bytes:
    """Read the whole stream, failing as soon as it exceeds ``max_bytes``."""
    chunks: list[bytes] = []
    total = 0
    while chunk := stream.read(CHUNK_SIZE):
        total += len(chunk)
        if total > max_bytes:
            raise FileTooLargeError(f"The file exceeds {max_bytes} bytes.")
        chunks.append(chunk)
    content = b"".join(chunks)
    if not content:
        raise EmptyFileError("The file is empty.")
    return content


def detect_type(content: bytes) -> DetectedType:
    """Identify a PDF by its signature, or UTF-8 text without NUL bytes."""
    if content.startswith(b"%PDF-"):
        return DetectedType(mime_type=PDF, extension=".pdf")
    if b"\x00" not in content:
        try:
            content.decode("utf-8")
        except UnicodeDecodeError:
            pass
        else:
            return DetectedType(mime_type=TEXT, extension=".txt")
    raise UnsupportedFileTypeError("Only PDF and UTF-8 text files are accepted.")


def sanitize_filename(name: str | None) -> str:
    """Keep the original name only as a label: no directories, no control characters."""
    if not name:
        return FALLBACK_FILENAME
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    base = unicodedata.normalize("NFC", base)
    base = "".join(ch for ch in base if unicodedata.category(ch)[0] != "C").strip()
    base = base.lstrip(".") or FALLBACK_FILENAME
    return base[:MAX_FILENAME_LENGTH]
