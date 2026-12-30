"""Assemble an immutable successor from the accepted batch and its parent."""

from datetime import datetime
from typing import Any
from uuid import uuid4

from asset_data.metadata.manifests import CaptureFile, DatasetRelease, SourceOutcome
from asset_data.metadata.models import DatasetDefinition
from asset_data.metadata.references import SourceReferences
from asset_data.release.references import reference_key
from asset_data.storage.object_store import ObjectStore
from asset_data.storage.parquet import write_partitions


def build_release(
    store: ObjectStore,
    contract: DatasetDefinition,
    references: SourceReferences,
    previous: DatasetRelease | None,
    *,
    additions: list[dict[str, Any]],
    receipts: list[CaptureFile],
    run_id: str,
    task_key: str | None,
    report_key: str,
    outcomes: dict[str, SourceOutcome],
    created_at: datetime,
) -> DatasetRelease:
    files = list(previous.files) if previous else []
    if additions:
        files.extend(write_partitions(store, contract, additions, registry=references))
    return DatasetRelease(
        dataset_id=contract.dataset_id,
        contract_snapshot=contract,
        release_id=uuid4().hex,
        contract_version=contract.version,
        parent_release_id=previous.release_id if previous else None,
        files=files,
        repeated_files=receipts,
        source_runs=list(dict.fromkeys([*(previous.source_runs if previous else []), run_id])),
        task_keys=[task_key] if task_key else [],
        quality_report={"report_key": report_key},
        outcomes=outcomes,
        created_at=created_at,
        registry_key=reference_key(references.version),
    )
