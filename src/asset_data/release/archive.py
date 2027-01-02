"""Immutable raw objects and their per-response provenance manifests."""

from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from typing import Any
from uuid import uuid4

from asset_data.metadata.raw import RawManifest
from asset_data.storage.object_store import DigestMismatch, ObjectStore, raw_key
from asset_data.storage.writes import write_immutable


@dataclass
class Evidence:
    store: ObjectStore
    provider_id: str
    source_dataset: str
    run_id: str
    parser_version: str
    mapping_version: str
    captured_at: datetime | None = None
    keys: list[str] = field(default_factory=list[str])
    manifests: list[str] = field(default_factory=list[str])

    def save(self, content: bytes, when: datetime, metadata: dict[str, Any]) -> None:
        key = raw_key(self.provider_id, self.source_dataset, when, self.run_id, content)
        write_immutable(self.store, key, content)
        evidence = RawManifest(
            **metadata,
            source=self.provider_id,
            source_dataset=self.source_dataset,
            run_id=self.run_id,
            raw_key=key,
            sha256=sha256(content).hexdigest(),
            fetched_at=when,
            parser_version=self.parser_version,
            mapping_version=self.mapping_version,
        )
        manifest = f"ops/runs/{self.run_id}/raw/{uuid4().hex}.json"
        write_immutable(self.store, manifest, evidence.model_dump_json(exclude_none=True).encode())
        self.keys.append(key)
        self.manifests.append(manifest)
        self.captured_at = when


def read_archive(store: ObjectStore, manifest_key: str) -> tuple[RawManifest, bytes]:
    """Verify the immutable raw object against its original manifest before replay."""
    manifest = RawManifest.model_validate_json(store.get(manifest_key).body)
    content = store.get(manifest.raw_key).body
    key = raw_key(
        manifest.source, manifest.source_dataset, manifest.fetched_at, manifest.run_id, content
    )
    if key != manifest.raw_key or manifest.sha256 != sha256(content).hexdigest():
        raise DigestMismatch("Archived content does not match its raw manifest")
    return manifest, content
