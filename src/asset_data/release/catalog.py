"""Publish complete dataset snapshots behind a conditionally replaced pointer."""

from collections import Counter
from hashlib import sha256
from typing import Any
from uuid import uuid4

from pydantic import TypeAdapter

from asset_data.metadata.manifests import CaptureFile, DatasetRelease, ParquetFile, ReleasePointer
from asset_data.metadata.models import DatasetDefinition
from asset_data.metadata.references import SourceReferences, load_references
from asset_data.metadata.registry import DatasetRegistry
from asset_data.release.references import pin_references, read_references
from asset_data.storage.object_store import ObjectStore, WriteConflict, key_segment
from asset_data.storage.parquet import bind_schema, read_source_records, verify_file
from asset_data.storage.writes import write_if_unchanged, write_immutable

_capture_index = TypeAdapter(list[CaptureFile])


def _history_key(row: dict[str, Any], columns: list[str]) -> tuple[object, ...]:
    return tuple(tuple(row[key]) if key == "quality_flags" else row[key] for key in columns)


def _manifest_key(dataset_id: str, release_id: str) -> str:
    return f"catalog/{key_segment(dataset_id)}/releases/{key_segment(release_id)}.json"


class ReleaseReader:
    """Resolve one immutable manifest and its pinned metadata for a query."""

    def __init__(self, store: ObjectStore) -> None:
        self.store = store

    def _pointer(self, dataset_id: str) -> tuple[ReleasePointer, str]:
        obj = self.store.get(f"catalog/{key_segment(dataset_id)}/latest.json")
        pointer = ReleasePointer.model_validate_json(obj.body)
        if pointer.manifest_key != _manifest_key(dataset_id, pointer.release_id):
            raise ValueError("Latest pointer contains an inconsistent manifest key")
        return pointer, obj.etag

    def resolve(self, dataset_id: str, release_id: str | None = None) -> DatasetRelease:
        pointer = None
        if release_id is None:
            pointer, _ = self._pointer(dataset_id)
            release_id = pointer.release_id
        try:
            body = self.store.get(_manifest_key(dataset_id, release_id)).body
        except FileNotFoundError as exc:
            if pointer is not None:
                raise ValueError("Latest pointer refers to a missing release manifest") from exc
            raise
        release = DatasetRelease.model_validate_json(body)
        if release.dataset_id != dataset_id or release.release_id != release_id:
            raise ValueError("Release identity differs from its manifest key")
        if pointer and pointer.schema_version != release.contract_version:
            raise ValueError("Latest pointer contains an inconsistent schema version")
        if release.schema_hash is not None:
            self.contract(release)
        elif any(
            not file.key.startswith(f"standard/{dataset_id}/schema=v{release.contract_version}/")
            for file in [*release.files, *release.repeated_files]
        ):
            raise ValueError("Missing schema hash on a release with hashed file keys")
        return release

    def contract(self, release: DatasetRelease) -> DatasetDefinition:
        snapshot = release.contract_snapshot
        if snapshot is None:
            raise ValueError("Release is missing its dataset definition")
        if (snapshot.dataset_id, snapshot.version) != (
            release.dataset_id,
            release.contract_version,
        ):
            raise ValueError("Contract snapshot identity differs from release")
        if release.schema_hash is not None and release.schema_hash != snapshot.schema_hash:
            raise ValueError("Manifest schema hash differs from the pinned definition")
        return snapshot

    def references(self, release: DatasetRelease) -> SourceReferences:
        if not release.registry_key:
            raise ValueError("Release has no pinned source metadata")
        return read_references(self.store, release.registry_key)


class ReleaseCatalog(ReleaseReader):
    """Commit or restore validated snapshots with an atomic pointer update."""

    def __init__(self, store: ObjectStore, datasets: DatasetRegistry | None = None) -> None:
        super().__init__(store)
        self.datasets = datasets or DatasetRegistry()

    def capture_state(
        self,
        dataset_id: str,
    ) -> tuple[DatasetRelease | None, str | None, list[CaptureFile]]:
        try:
            pointer, etag = self._pointer(dataset_id)
        except FileNotFoundError:
            return None, None, []
        release = self.resolve(dataset_id, pointer.release_id)
        if pointer.schema_version != release.contract_version:
            raise ValueError("Latest pointer contains an inconsistent schema version")
        return release, etag, self._pending(pointer, dataset_id)

    def _pending(self, pointer: ReleasePointer, dataset_id: str) -> list[CaptureFile]:
        if pointer.capture_index_key is None:
            return []
        body = self.store.get(pointer.capture_index_key).body
        if (
            pointer.capture_index_key
            != f"catalog/{dataset_id}/captures/{sha256(body).hexdigest()}.json"
        ):
            raise ValueError("Capture index digest differs from the published pointer")
        return _capture_index.validate_json(body)

    def acknowledge_repeats(
        self, release: DatasetRelease, expected_etag: str, repeats: list[CaptureFile]
    ) -> None:
        pointer, etag = self._pointer(release.dataset_id)
        if expected_etag != etag or pointer.release_id != release.release_id:
            raise WriteConflict("Capture evidence changed during collection")
        # The pointer stays small even when many manual imports reuse the same release.
        pending = self._pending(pointer, release.dataset_id)
        registry = self.references(release)
        contract = self.contract(release)
        for file in repeats:
            self._verify_file(contract, file, registry)
        body = _capture_index.dump_json([*pending, *repeats])
        key = f"catalog/{release.dataset_id}/captures/{sha256(body).hexdigest()}.json"
        write_immutable(self.store, key, body)
        self._replace_pointer(release, expected_etag, key)

    def publish(
        self, dataset_id: str, release: DatasetRelease, *, expected_etag: str | None = None
    ) -> None:
        if release.dataset_id != dataset_id:
            raise ValueError("Release dataset differs from catalog dataset")
        approved = self.datasets.get_dataset(dataset_id, release.contract_version)
        if release.contract_snapshot is None:
            release.contract_snapshot = approved
        elif release.contract_snapshot.model_dump() != approved.model_dump():
            raise ValueError("Contract snapshot differs from the admitted contract")
        if release.schema_hash is None:
            release.schema_hash = approved.schema_hash
        elif release.schema_hash != approved.schema_hash:
            raise ValueError("Manifest schema hash differs from the admitted definition")
        if release.registry_key is None:
            references = load_references(self.datasets.root)
            release.registry_key = pin_references(self.store, references)
        key = _manifest_key(dataset_id, release.release_id)
        try:
            pointer, etag = self._pointer(dataset_id)
            parent = pointer.release_id
        except FileNotFoundError:
            etag = parent = None
            pointer = None
        if expected_etag is not None and etag != expected_etag:
            raise WriteConflict(f"Capture evidence changed for {dataset_id}")
        if release.release_id == parent:
            if self.resolve(dataset_id, parent).model_dump(mode="json") == release.model_dump(
                mode="json"
            ):
                return
            raise WriteConflict(key)
        if release.parent_release_id != parent:
            raise WriteConflict(f"Dataset {dataset_id} has advanced to {parent!r}")
        if parent is not None and pointer is not None:
            inherited = [
                *self.resolve(dataset_id, parent).repeated_files,
                *self._pending(pointer, dataset_id),
            ]
            runs = (file.source_run for file in inherited if file.source_run)
            release.source_runs = list(dict.fromkeys([*release.source_runs, *runs]))
            release.repeated_files = list(
                {f.key: f for f in [*inherited, *release.repeated_files]}.values()
            )
        self._verify_release(release)
        if parent is not None:
            self._verify_history(self.resolve(dataset_id, parent), release)
        bind_schema(self.store, approved)
        manifest = release.model_dump_json().encode()
        write_immutable(self.store, key, manifest)
        if self.store.get(key).body != manifest:
            raise ValueError("Manifest read-back differs from proposed release")
        self._replace_pointer(release, etag)

    def recover(self, dataset_id: str, release_id: str, *, expected_release_id: str) -> None:
        """Restore a verified ancestor while guarding against concurrent publication."""
        current, etag = self._pointer(dataset_id)
        if current.release_id != expected_release_id:
            raise WriteConflict(f"Expected {expected_release_id!r}, found {current.release_id!r}")
        release = self.resolve(dataset_id, current.release_id)
        seen: set[str] = set()
        while release.release_id != release_id:
            if release.parent_release_id is None or release.release_id in seen:
                raise ValueError(f"Release {release_id!r} is outside the published lineage")
            seen.add(release.release_id)
            release = self.resolve(dataset_id, release.parent_release_id)
        self._verify_release(release)
        capture_key = current.capture_index_key if current.release_id == release_id else None
        self._replace_pointer(release, etag, capture_key)

    def _verify_release(self, release: DatasetRelease) -> None:
        if len({file.key for file in release.files}) != len(release.files):
            raise ValueError("Duplicate file in release")
        contract = self.contract(release)
        registry = self.references(release)
        for file in [*release.files, *release.repeated_files]:
            self._verify_file(contract, file, registry)

    def _verify_file(
        self, contract: DatasetDefinition, file: ParquetFile, registry: SourceReferences
    ) -> None:
        verify_file(self.store, contract, file, registry=registry)

    def _verify_history(self, parent: DatasetRelease, release: DatasetRelease) -> None:
        old, new = self.contract(parent), self.contract(release)
        if old.version != new.version:
            raise ValueError("Migrate history into an isolated prefix before changing version")
        if old.schema_hash != new.schema_hash:
            raise ValueError("Dataset schema changed. Migrate history into an isolated prefix.")
        prior_keys = {file.key for file in parent.files}
        current_keys = {file.key for file in release.files}
        retired = prior_keys - current_keys
        if not retired:
            return
        # Repartitioning may change file boundaries. Every prior version, including
        # its timestamps and quality, must still be present in the replacement files.
        columns = list(self.contract(parent).source_fields)
        required_fields = set(columns)
        missing: Counter[tuple[object, ...]] = Counter(
            _history_key(row, columns)
            for file in parent.files
            if file.key in retired
            for row in read_source_records(self.store, file)
        )
        for file in release.files:
            if file.key in prior_keys:
                continue
            for row in read_source_records(self.store, file):
                if not required_fields.issubset(row):
                    raise ValueError("Replacement schema omits fields from published history")
                version = _history_key(row, columns)
                if version in missing:
                    missing[version] -= 1
                    if missing[version] == 0:
                        del missing[version]
            if not missing:
                return
        raise ValueError(f"Release omits {missing.total()} rows from published history")

    def _replace_pointer(
        self,
        release: DatasetRelease,
        etag: str | None,
        capture_index_key: str | None = None,
    ) -> None:
        # A rollback to the same release ID must still invalidate earlier ETags.
        pointer = ReleasePointer(
            release_id=release.release_id,
            manifest_key=_manifest_key(release.dataset_id, release.release_id),
            schema_version=release.contract_version,
            generation=uuid4().hex,
            capture_index_key=capture_index_key,
        )
        write_if_unchanged(
            self.store,
            f"catalog/{release.dataset_id}/latest.json",
            pointer.model_dump_json().encode(),
            expected_etag=etag,
        )
