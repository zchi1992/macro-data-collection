"""Enforce the two pre-cutover file contracts and their admitted source mappings."""

from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import cast

from asset_data.domain import QualityStatus, VintageSource
from asset_data.metadata.models import DatasetContract, FieldSpec
from asset_data.metadata.references import (
    InstrumentConfig,
    ProviderSymbolConfig,
    SourceReferences,
    load_references,
)

PUBLISHABLE = frozenset({"valid", "warning"})


@lru_cache(maxsize=16)
def _registry(config_root: Path) -> SourceReferences:
    return load_references(config_root)


def resolve_source(
    contract: DatasetContract, row: Mapping[str, object], registry: SourceReferences | None
) -> tuple[InstrumentConfig, ProviderSymbolConfig]:
    registry = registry or _registry(contract.config_root)
    try:
        instrument = registry.instrument(str(row.get("instrument_id")))
        mapping = registry.mapping_for(instrument.instrument_id, str(row.get("provider_id")))
    except KeyError as error:
        raise ValueError(f"Unregistered instrument or source: {error}") from error
    if (
        mapping.provider_symbol != row.get("provider_symbol")
        or mapping.transform_json.get("contract_id") != contract.dataset_id
        or mapping.transform_json.get("contract_version") != contract.version
    ):
        raise ValueError(
            f"Source mapping is not admitted to {contract.dataset_id} v{contract.version}"
        )
    return instrument, mapping


def _fits_decimal(value: object) -> bool:
    if not isinstance(value, Decimal) or not value.is_finite():
        return False
    if value.is_zero():
        return True
    # Decimal128(38, 12) stores up to 26 integral and 12 fractional digits.
    digits = value.as_tuple().digits
    significant = len(digits)
    while digits[significant - 1] == 0:
        significant -= 1
    return value.adjusted() < 26 and value.adjusted() - significant + 1 >= -12


def _check_type(name: str, field: FieldSpec, value: object) -> None:
    if value is None and field.nullable:
        return
    match field.type:
        case "string":
            valid = isinstance(value, str) and bool(value.strip())
        case "date":
            valid = type(value) is date
        case "timestamp":
            valid = isinstance(value, datetime) and value.utcoffset() == timedelta(0)
        case "time":
            valid = isinstance(value, time) and value.tzinfo is None
        case "list[string]":
            valid = isinstance(value, list) and all(
                isinstance(item, str) and bool(item.strip()) for item in cast(list[object], value)
            )
        case "integer":
            valid = type(value) is int and -(2**63) <= value < 2**63
        case "decimal":
            valid = _fits_decimal(value)
    if not valid:
        raise ValueError(f"{name} must be a non-null {field.type} of the declared precision")


def _require(row: Mapping[str, object], expected: Mapping[str, object]) -> None:
    for key, value in expected.items():
        if row.get(key) != value:
            raise ValueError(f"{key} must be {value!r} for this mapping")


def validate_record(
    contract: DatasetContract,
    record: Mapping[str, object],
    *,
    registry: SourceReferences | None = None,
) -> None:
    unknown = record.keys() - contract.fields.keys()
    if unknown:
        raise ValueError(f"Unmapped fields: {sorted(unknown)}")
    for name, spec in contract.fields.items():
        _check_type(name, spec, record.get(name))
    instrument, mapping = resolve_source(contract, record, registry)
    if record["quality_status"] not in set(QualityStatus):
        raise ValueError("Unknown quality_status")
    available = cast(datetime, record["available_at"])
    ingested = cast(datetime, record["ingested_at"])
    if available > ingested:
        raise ValueError("Availability follows ingestion")
    if record["vintage_source"] == VintageSource.INGESTION_SNAPSHOT:
        if available != ingested or record.get("provider_vintage_date") is not None:
            raise ValueError("An ingestion snapshot is first available when captured")
    elif record["vintage_source"] == VintageSource.PROVIDER:
        if (
            mapping.provider_id != "fred"
            or contract.dataset_id != "series_observations"
            or record.get("provider_vintage_date") != available.date()
        ):
            raise ValueError("Missing or conflicting official vintage")
    else:
        raise ValueError("Unknown availability basis")
    if contract.dataset_id == "series_observations":
        published = cast(datetime | None, record.get("release_at"))
        if published is not None and (mapping.provider_id != "wind" or published > ingested):
            raise ValueError("Unsupported or future release_at for this source")
        _require(
            record,
            {
                "frequency": instrument.frequency,
                "unit": instrument.unit,
                "curve_id": mapping.transform_json.get("curve_id"),
                "tenor": mapping.transform_json.get("tenor"),
                "price_basis": instrument.metadata_json.get("price_basis"),
                "adjusted_value": None,
            },
        )
    elif contract.dataset_id == "market_bars":
        start = cast(datetime, record["bar_time_utc"])
        _require(
            record,
            {
                "session_date": start.date(),
                "interval": "1d",
                "venue": mapping.transform_json.get("venue"),
                "currency": instrument.quote_currency,
                "price_type": instrument.price_type,
                "adjustment_type": None,
                "adjusted_close": None,
                "settlement": None,
            },
        )
        if start.time() != time.min:
            raise ValueError("Daily interval must start at UTC midnight")
        if available - start < timedelta(days=1):
            raise ValueError("Completed candle cannot be available before the interval end")
        low, high, op, close, volume = (
            cast(Decimal, record[k]) for k in ("low", "high", "open", "close", "volume")
        )
        if not low <= min(op, close) <= max(op, close) <= high or volume < 0:
            raise ValueError("Candle OHLC bounds or volume invalid")
