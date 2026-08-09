from __future__ import annotations

import gzip
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse
from uuid import UUID

from asset_data.domain import RawResponse


@dataclass(frozen=True)
class StoredPayload:
    storage_uri: str
    sha256: str
    size_bytes: int


class LocalRawStore:
    """Immutable local raw payload archive.

    Files are created with O_EXCL so a payload identifier can never be overwritten.
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    def put(self, payload_id: UUID, response: RawResponse) -> StoredPayload:
        ingestion_date = response.fetched_at.date().isoformat()
        directory = (
            self.root / response.provider_id / response.dataset / f"ingestion_date={ingestion_date}"
        )
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{payload_id}.bin.gz"
        compressed = gzip.compress(response.content, mtime=0)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(compressed)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        digest = hashlib.sha256(response.content).hexdigest()
        return StoredPayload(
            storage_uri=target.resolve().as_uri(),
            sha256=digest,
            size_bytes=len(response.content),
        )

    def read(self, storage_uri: str) -> bytes:
        parsed = urlparse(storage_uri)
        if parsed.scheme != "file":
            raise ValueError("LocalRawStore only supports file:// URIs")
        with gzip.open(Path(unquote(parsed.path)), "rb") as handle:
            return handle.read()
