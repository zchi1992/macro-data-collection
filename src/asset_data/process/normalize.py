"""Normalize parsed observations using the reviewed source mapping."""

import json
from datetime import datetime

from asset_data.domain import MarketBar, SeriesObservation, VintageSource
from asset_data.metadata.models import DatasetContract
from asset_data.metadata.references import SourceReferences
from asset_data.validate.contracts import resolve_source, validate_record


def standardize_record(
    contract: DatasetContract,
    record: SeriesObservation | MarketBar,
    *,
    ingested_at: datetime,
    registry: SourceReferences | None = None,
) -> dict[str, object]:
    """Bind a parsed provider fact to its approved dimensions and validate it."""
    source = record.model_dump(mode="python")
    instrument, mapping = resolve_source(contract, source, registry)
    row: dict[str, object] = {key: source.get(key) for key in contract.fields}
    row["quality_flags"] = json.dumps(
        [flag.model_dump(mode="json") for flag in record.quality_flags], sort_keys=True
    )
    row["ingested_at"] = ingested_at
    if isinstance(record, SeriesObservation):
        row.update(
            curve_id=mapping.transform_json.get("curve_id"),
            tenor=mapping.transform_json.get("tenor"),
            price_basis=instrument.metadata_json.get("price_basis"),
        )
        if record.vintage_source == VintageSource.INGESTION_SNAPSHOT:
            row["available_at"] = ingested_at
    else:
        row.update(
            venue=mapping.transform_json.get("venue"),
            available_at=ingested_at,
            vintage_source=VintageSource.INGESTION_SNAPSHOT.value,
        )
    validate_record(contract, row, registry=registry)
    return row
