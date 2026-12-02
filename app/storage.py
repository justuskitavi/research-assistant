"""Private file storage for PDFs being ingested.

Files are keyed by owner and SHA-256, so they are never shared across users. The
interface is small so it can be swapped for S3/MinIO.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from app.settings import get_settings


class LocalStorage:
    def __init__(self, base_dir: Path) -> None:
        self.base = Path(base_dir)

    def key_for(self, owner_id: uuid.UUID, sha256: str) -> str:
        return f"{owner_id}/{sha256}.pdf"

    def path(self, key: str) -> Path:
        p = (self.base / key).resolve()
        if self.base.resolve() not in p.parents:
            raise ValueError("invalid storage key")
        return p

    def put(self, owner_id: uuid.UUID, sha256: str, data: bytes) -> str:
        key = self.key_for(owner_id, sha256)
        p = self.path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)
        return key

    def read(self, key: str) -> bytes:
        return self.path(key).read_bytes()

    def delete(self, key: str) -> None:
        self.path(key).unlink(missing_ok=True)


def get_storage() -> LocalStorage:
    return LocalStorage(get_settings().storage_dir)
