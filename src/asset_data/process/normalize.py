"""Bind admitted rate observations directly to the public business fields."""

from datetime import UTC, datetime, time

from asset_data.domain import MarketBar, QualityStatus, SeriesObservation, VintageSource
from asset_data.metadata.models import DatasetDefinition
from asset_data.metadata.references import SourceReferences
from asset_data.validate.contracts import PUBLISHABLE, resolve_source, validate_record


def standardize_record(
    contract: DatasetDefinition,
    record: SeriesObservation | MarketBar,
    *,
    ingested_at: datetime,
    registry: SourceReferences | None = None,
) -> dict[str, object]:
    if not isinstance(record, SeriesObservation):
        raise ValueError("Only rate observations are admitted")
    if record.quality_status not in PUBLISHABLE:
        raise ValueError("Unpublishable quality status")
    vintage = record.provider_vintage_date
    if vintage is not None:
        if (
            record.vintage_source != VintageSource.PROVIDER
            or record.available_at != datetime.combine(vintage, time.min, tzinfo=UTC)
        ):
            raise ValueError("Conflicting official vintage")
    elif record.vintage_source != VintageSource.INGESTION_SNAPSHOT:
        raise ValueError("Missing availability evidence")
    flags = list(dict.fromkeys(flag.rule_id for flag in record.quality_flags))
    if not flags and record.quality_status == QualityStatus.WARNING:
        flags.append("legacy_warning")
    row: dict[str, object] = {
        "instrument_id": record.instrument_id,
        "provider": record.provider_id,
        "provider_code": record.provider_symbol,
        "observation_date": record.observation_date,
        "observation_time": None,
        contract.measure: record.value,
        "release_at": record.release_at,
        "ingested_at": ingested_at,
        "quality_flags": flags,
        "provider_vintage_date": vintage,
        "revision_number": record.revision_number,
    }
    instrument, mapping = resolve_source(contract, row, registry)
    if record.unit != instrument.unit:
        raise ValueError("Observation unit differs from the source mapping")
    if record.frequency != instrument.frequency:
        raise ValueError("Observation frequency differs from the source mapping")
    if "tenor" in contract.fields:
        row["tenor"] = mapping.transform_json["tenor"]
    validate_record(contract, row, registry=registry)
    return row
