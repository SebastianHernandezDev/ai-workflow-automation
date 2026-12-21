"""Storage of original uploaded files behind an interface (local disk for now).

Paths are derived from the profile and the content hash, never from the
client's file name, so a crafted name cannot escape the storage root.
"""

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.domain.enums import Profile


@dataclass(frozen=True, slots=True)
class StoredFile:
    path: str  # relative to the storage root, as kept in documents.storage_path
    created: bool  # False when an identical file was already stored


class FileStorage(Protocol):
    def save(self, content: bytes, *, profile: Profile, sha256: str, extension: str) -> StoredFile:
        """Store ``content`` and return its relative path."""
        ...

    def delete(self, path: str) -> None:
        """Remove a stored file; missing files are ignored."""
        ...

    def read(self, path: str) -> bytes:
        """Content of a stored file. Raises FileNotFoundError if it is missing."""
        ...


class LocalFileStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def save(self, content: bytes, *, profile: Profile, sha256: str, extension: str) -> StoredFile:
        relative = f"{profile.value}/{sha256[:2]}/{sha256}{extension}"
        target = self._resolve(relative)
        if target.exists():
            return StoredFile(path=relative, created=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Write to a temporary file in the same directory, then rename atomically,
        # so a crash never leaves a half-written file under the final name.
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as tmp:
                tmp.write(content)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        return StoredFile(path=relative, created=True)

    def delete(self, path: str) -> None:
        self._resolve(path).unlink(missing_ok=True)

    def read(self, path: str) -> bytes:
        return self._resolve(path).read_bytes()

    def _resolve(self, relative: str) -> Path:
        target = (self.root / relative).resolve()
        if not target.is_relative_to(self.root):
            raise ValueError("Path escapes the storage root.")
        return target
