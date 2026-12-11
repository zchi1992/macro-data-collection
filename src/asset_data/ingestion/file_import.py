from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

import pyarrow.parquet as pq
import yaml
from pydantic import BaseModel, ConfigDict, Field

from asset_data.domain import SeriesObservation, VintageSource
from asset_data.registry.loader import Registry


class ImportMapping(BaseModel):
    """An operator-reviewed export mapping. Both permission and admission are opt-in."""

    model_config = ConfigDict(extra="forbid")
    authorized: bool = False
    admitted: bool = False
    version: str = Field(min_length=1)
    dataset_id: Literal["series_observations"]
    contract_version: int
    symbols: dict[str, str] = Field(min_length=1)
    columns: dict[str, str]
    frequency: str

    @classmethod
    def from_yaml(cls, path: Path) -> ImportMapping:
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class RawDatasetBatch:
    name: str
    content: bytes
    content_type: str
    run_id: str


def import_file(path: Path, mapping: ImportMapping, run_id: str) -> RawDatasetBatch:
    """Read the authorized export as opaque bytes. Parsing follows raw persistence."""
    if not mapping.authorized:
        raise PermissionError("Wind export storage authorization is required")
    content_type = {
        ".csv": "text/csv",
        ".parquet": "application/vnd.apache.parquet",
    }.get(path.suffix.lower(), "application/octet-stream")
    return RawDatasetBatch(path.name, path.read_bytes(), content_type, run_id)


def parse_file(
    batch: RawDatasetBatch,
    mapping: ImportMapping,
    registry: Registry,
    ingested_at: datetime,
) -> tuple[list[SeriesObservation], list[date]]:
    if not mapping.admitted:
        raise ValueError("Wind export mapping has not been admitted")
    required = {"provider_symbol", "observation_date", "value", "unit"}
    if set(mapping.columns) != required or len(set(mapping.columns.values())) != len(required):
        raise ValueError("Wind mapping requires distinct source columns for all canonical fields")
    if batch.content_type == "text/csv":
        reader = csv.DictReader(io.StringIO(batch.content.decode("utf-8-sig")), strict=True)
        headers = reader.fieldnames or []
        rows = list(reader)
    elif batch.content_type == "application/vnd.apache.parquet":
        table = pq.ParquetFile(io.BytesIO(batch.content)).read()  # pyright: ignore[reportUnknownMemberType]
        headers = table.column_names
        rows = table.to_pylist()
    else:
        raise ValueError("Wind exports must use CSV or Parquet")
    if len(headers) != len(set(headers)) or not set(mapping.columns.values()).issubset(headers):
        raise ValueError("Wind export headers differ from the reviewed mapping")
    records: list[SeriesObservation] = []
    missing: list[date] = []
    for row in rows:
        if None in row:
            raise ValueError("Unexpected extra CSV field")
        fields = {field: row[column] for field, column in mapping.columns.items()}
        symbol = fields["provider_symbol"]
        instrument = registry.instrument(mapping.symbols[symbol])
        expected = registry.mapping_for(instrument.instrument_id, "wind")
        if (
            symbol != expected.provider_symbol
            or expected.transform_json.get("contract_id") != mapping.dataset_id
            or expected.transform_json.get("contract_version") != mapping.contract_version
            or fields["unit"] != instrument.unit
            or mapping.frequency != instrument.frequency
        ):
            raise ValueError(
                "Wind export identity, unit, frequency or contract differs from registry"
            )
        # Date-only observation periods avoid silently discarding timezone or time-of-day.
        period = date.fromisoformat(str(fields["observation_date"]))
        if fields["value"] in ("", None):
            missing.append(period)
            continue
        records.append(
            SeriesObservation(
                instrument_id=instrument.instrument_id,
                provider_id="wind",
                provider_symbol=symbol,
                observation_date=period,
                value=Decimal(str(fields["value"])),
                unit=fields["unit"],
                frequency=mapping.frequency,
                available_at=ingested_at,
                observed_at=ingested_at,
                vintage_source=VintageSource.INGESTION_SNAPSHOT,
            )
        )
    return records, missing
