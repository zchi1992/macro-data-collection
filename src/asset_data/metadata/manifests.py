"""On-disk metadata for files, immutable releases and current pointers."""

from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from asset_data.metadata.models import DatasetContract
from asset_data.metadata.raw import RawManifest as RawManifest

type Layout = Literal["unpartitioned", "year", "year_month"]


class ParquetFile(BaseModel):
    key: str
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    row_count: int = Field(gt=0)
    min_date: date
    max_date: date
    partition_values: dict[str, str]
    layout: Layout


class CaptureFile(ParquetFile):
    # Older capture indexes only contained the file metadata.
    source_run: str | None = None
    report_key: str | None = None


class SourceOutcome(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: str
    last_success_at: datetime | None = None
    missing_ranges: list[str] = Field(default_factory=list)


class DatasetRelease(BaseModel):
    dataset_id: str
    release_id: str
    contract_version: int = Field(default=1, gt=0)
    parent_release_id: str | None = None
    files: list[ParquetFile]
    # Captures initially equal to the preceding fact, retained for late revisions.
    repeated_files: list[CaptureFile] = Field(default_factory=list[CaptureFile])
    contract_snapshot: DatasetContract | None = Field(default=None, exclude_if=lambda v: v is None)
    registry_key: str | None = None
    source_runs: list[str] = Field(default_factory=list)
    task_keys: list[str] = Field(default_factory=list)
    quality_report: dict[str, Any] = Field(default_factory=dict)
    outcomes: dict[str, SourceOutcome] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("contract_snapshot", mode="before")
    @classmethod
    def read_legacy_snapshot(
        cls, value: dict[str, Any] | DatasetContract | None
    ) -> dict[str, Any] | DatasetContract | None:
        # Older immutable manifests include a retired description in the snapshot.
        if isinstance(value, dict) and "grain" in value:
            return {key: item for key, item in value.items() if key != "grain"}
        return value


class ReleasePointer(BaseModel):
    release_id: str
    manifest_key: str
    schema_version: int
    generation: str | None = None
    capture_index_key: str | None = None
