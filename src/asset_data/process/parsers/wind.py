from __future__ import annotations

import csv
import io
from datetime import date, datetime

import pyarrow.parquet as pq

from asset_data.domain import SeriesObservation, VintageSource
from asset_data.metadata.references import SourceReferences
from asset_data.process.parsers.rates import RateFields
from asset_data.providers.files import ImportMapping, RawDatasetBatch

PARSER_VERSION = "wind-file-v1"


def parse_file(
    batch: RawDatasetBatch,
    mapping: ImportMapping,
    registry: SourceReferences,
    ingested_at: datetime,
) -> tuple[list[SeriesObservation], list[date]]:
    if not mapping.admitted:
        raise ValueError("Wind export mapping has not been admitted")
    # Preserve prior mapping files and their hashes for archived imports.
    code = "provider_code" if "provider_code" in mapping.columns else "provider_symbol"
    required = {code, "observation_date", "value", "unit"}
    distinct = len(set(mapping.columns.values())) == len(mapping.columns)
    if not distinct or set(mapping.columns) - {"release_at"} != required:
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
        symbol = fields[code]
        instrument = registry.instrument(mapping.symbols[symbol])
        expected = registry.mapping_for(instrument.instrument_id, "wind")
        columns = RateFields.resolve(
            expected, date=mapping.columns["observation_date"], value=mapping.columns["value"]
        )
        if (
            columns.date != mapping.columns["observation_date"]
            or columns.value != mapping.columns["value"]
        ):
            raise ValueError("Wind export columns differ from the admitted source mapping")
        if (
            symbol != expected.provider_symbol
            or expected.transform_json.get("dataset_id") != mapping.dataset_id
            or expected.transform_json.get("version") != mapping.contract_version
            or fields["unit"] != columns.unit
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
        published = fields.get("release_at")
        release_at = None
        if published not in ("", None):
            release_at = datetime.fromisoformat(str(published))
            if release_at.utcoffset() is None:
                raise ValueError("Wind release_at requires a timestamp with a UTC offset")
        records.append(
            SeriesObservation(
                instrument_id=instrument.instrument_id,
                provider_id="wind",
                provider_symbol=symbol,
                observation_date=period,
                value=columns.parse(fields["value"]),
                unit=instrument.unit or "percent",
                frequency=mapping.frequency,
                release_at=release_at,
                available_at=ingested_at,
                observed_at=ingested_at,
                vintage_source=VintageSource.INGESTION_SNAPSHOT,
            )
        )
    return records, missing
