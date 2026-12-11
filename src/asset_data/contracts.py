"""Versioned definitions and validation of standardized research records."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Self, cast

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from asset_data.domain import MarketBar, QualityStatus, SeriesObservation, VintageSource
from asset_data.registry.loader import (
    InstrumentConfig,
    ProviderSymbolConfig,
    Registry,
    load_registry,
)
from asset_data.settings import get_settings


class FieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["string", "date", "timestamp", "decimal", "integer"]
    nullable: bool = False


class PartitionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    layout: Literal["unpartitioned", "year", "year_month"]
    date_field: str
    rationale: str


class DatasetContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dataset_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    version: int = Field(ge=1)
    family: str
    grain: str
    business_key: list[str] = Field(min_length=1)
    fields: dict[str, FieldSpec]
    measures: str
    dimensions: str
    time_semantics: str
    missing_values: str
    provenance: str
    deduplication: str
    quality_rules: list[str]
    mapping: str
    fixtures: list[str] = Field(min_length=1)
    partition: PartitionPolicy
    config_root: Path = Field(default_factory=lambda: default_config_root(), exclude=True)

    @model_validator(mode="after")
    def validate_dimensions(self) -> Self:
        if len(set(self.business_key)) != len(self.business_key):
            raise ValueError("Duplicate field in business key")
        for name in self.business_key:
            if name not in self.fields or self.fields[name].nullable:
                raise ValueError(f"Invalid business key field {name}")
        field = self.fields.get(self.partition.date_field)
        if field is None or field.type != "date" or field.nullable:
            raise ValueError("Partition date field must be a required date")
        return self


def default_config_root() -> Path:
    settings = get_settings()
    configured = settings.config_root
    if configured.exists() or "config_root" in settings.model_fields_set:
        return configured.resolve()
    return Path(__file__).resolve().parent / "config"


def load_contract(
    dataset_id: str, version: int, *, config_root: Path | None = None
) -> DatasetContract:
    """Load the specifically requested revision, including from an installed wheel."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", dataset_id) or type(version) is not int or version < 1:
        raise ValueError("Invalid contract identifier or version")
    root = (config_root or default_config_root()).resolve()
    return _load_contract(root, dataset_id, version)


@lru_cache(maxsize=64)
def _load_contract(root: Path, dataset_id: str, version: int) -> DatasetContract:
    path = root / "contracts" / dataset_id / f"v{version}.yaml"
    if not path.is_file():
        raise ValueError(f"No admitted contract for {dataset_id} v{version}")
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError(f"{path} must contain a contract mapping")
    contract = DatasetContract.model_validate(
        cast(dict[str, object], document) | {"config_root": root}
    )
    if (contract.dataset_id, contract.version) != (dataset_id, version):
        raise ValueError(f"Contract identity disagrees with {path}")
    return contract


@lru_cache(maxsize=16)
def _registry(config_root: Path) -> Registry:
    return load_registry(config_root)


def _source(
    contract: DatasetContract, row: Mapping[str, object], registry: Registry | None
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
    contract: DatasetContract, record: Mapping[str, object], *, registry: Registry | None = None
) -> None:
    unknown = record.keys() - contract.fields.keys()
    if unknown:
        raise ValueError(f"Unmapped fields: {sorted(unknown)}")
    for name, spec in contract.fields.items():
        _check_type(name, spec, record.get(name))
    instrument, mapping = _source(contract, record, registry)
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
        _require(
            record,
            {
                "frequency": instrument.frequency,
                "unit": instrument.unit,
                "curve_id": mapping.transform_json.get("curve_id"),
                "tenor": mapping.transform_json.get("tenor"),
                "price_basis": instrument.metadata_json.get("price_basis"),
                "adjusted_value": None,
                "release_at": None,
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


def standardize_record(
    contract: DatasetContract,
    record: SeriesObservation | MarketBar,
    *,
    ingested_at: datetime,
    registry: Registry | None = None,
) -> dict[str, object]:
    """Bind a parsed provider fact to its approved dimensions and validate it."""
    source = record.model_dump(mode="python")
    instrument, mapping = _source(contract, source, registry)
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


def fact_hash(contract: DatasetContract, record: Mapping[str, object]) -> str:
    """Hash fact content independently of repeat capture time and quality review."""
    excluded = {"quality_status", "quality_flags", "ingested_at"}
    if record.get("vintage_source") == VintageSource.INGESTION_SNAPSHOT:
        excluded.add("available_at")
    content: dict[str, Any] = {}
    for name in contract.fields.keys() - excluded:
        value = record.get(name)
        if isinstance(value, Decimal):
            integral, _, fraction = format(value, "f").partition(".")
            fraction = fraction.rstrip("0")
            value = (integral + "." + fraction if fraction else integral) if value else "0"
        elif isinstance(value, date):
            value = value.isoformat()
        content[name] = value
    data = json.dumps(content, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()
