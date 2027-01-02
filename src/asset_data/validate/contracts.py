"""Validate native rate observations against their pinned definitions and mappings."""

from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import cast

from asset_data.metadata.models import DatasetDefinition, FieldSpec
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
    contract: DatasetDefinition, row: Mapping[str, object], registry: SourceReferences | None
) -> tuple[InstrumentConfig, ProviderSymbolConfig]:
    registry = registry or _registry(contract.config_root)
    try:
        instrument = registry.instrument(str(row.get("instrument_id")))
        mapping = registry.mapping_for(instrument.instrument_id, str(row.get("provider")))
    except KeyError as error:
        raise ValueError(f"Instrument or source is not admitted: {error}") from error
    if (
        mapping.provider_symbol != row.get("provider_code")
        or mapping.transform_json.get("dataset_id") != contract.dataset_id
        or mapping.transform_json.get("version") != contract.version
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
    contract: DatasetDefinition,
    record: Mapping[str, object],
    *,
    registry: SourceReferences | None = None,
) -> None:
    fields = contract.source_fields
    unknown = record.keys() - fields.keys()
    if unknown:
        raise ValueError(f"Unmapped fields: {sorted(unknown)}")
    for name, spec in fields.items():
        _check_type(name, spec, record.get(name))
    instrument, mapping = resolve_source(contract, record, registry)
    ingested = cast(datetime, record["ingested_at"])
    vintage = cast(date | None, record.get("provider_vintage_date"))
    if vintage is not None and (mapping.provider_id != "fred" or vintage > ingested.date()):
        raise ValueError("Unsupported or future official vintage")
    published = cast(datetime | None, record.get("release_at"))
    if published is not None and (mapping.provider_id != "wind" or published > ingested):
        raise ValueError("Unsupported or future release_at for this source")
    flags = cast(list[str], record["quality_flags"])
    if len(flags) != len(set(flags)):
        raise ValueError("Duplicate quality_flags")
    if instrument.unit != contract.fields[contract.measure].unit:
        raise ValueError("Source unit differs from the dataset measure")
    _require(record, {"observation_time": None})
    if "tenor" in contract.fields:
        _require(record, {"tenor": mapping.transform_json.get("tenor")})
    # Verify immutable v1 files against their original pinned mappings.
    if "unit" in contract.fields:
        _require(record, {"unit": instrument.unit})
    if "curve_id" in contract.fields:
        _require(record, {"curve_id": mapping.transform_json.get("curve_id")})
