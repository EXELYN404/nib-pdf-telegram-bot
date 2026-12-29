"""Deteksi PDF duplikat per pengguna memakai hash SHA-256 (tanpa AI/API)."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path


def file_digest(path: Path, chunk_size: int = 1 << 20) -> str:
    """SHA-256 isi file; nama file tidak ikut dihitung."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class SeenDocument:
    file_name: str
    seen_at: float

    def age_seconds(self, now: float | None = None) -> float:
        return max(0.0, (now or time.time()) - self.seen_at)


class DuplicateTracker:
    """Ingat PDF yang sudah dikonversi per pengguna dalam jendela waktu tertentu."""

    def __init__(self, window_seconds: float, max_entries: int = 2000) -> None:
        self.window_seconds = window_seconds
        self.max_entries = max_entries
        self._seen: dict[tuple[int, str], SeenDocument] = {}

    def __len__(self) -> int:
        return len(self._seen)

    def _prune(self, now: float) -> None:
        expired = [
            key for key, item in self._seen.items()
            if now - item.seen_at > self.window_seconds
        ]
        for key in expired:
            del self._seen[key]
        overflow = len(self._seen) - self.max_entries
        if overflow > 0:
            oldest = sorted(self._seen.items(), key=lambda item: item[1].seen_at)
            for key, _ in oldest[:overflow]:
                del self._seen[key]

    def check(self, user_id: int, digest: str) -> SeenDocument | None:
        now = time.time()
        self._prune(now)
        return self._seen.get((user_id, digest))

    def remember(self, user_id: int, digest: str, file_name: str) -> None:
        now = time.time()
        self._seen[(user_id, digest)] = SeenDocument(file_name=file_name, seen_at=now)
        self._prune(now)

    def forget(self, user_id: int, digest: str) -> None:
        self._seen.pop((user_id, digest), None)

    def clear(self) -> None:
        self._seen.clear()
