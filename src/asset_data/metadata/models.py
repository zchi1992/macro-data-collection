"""Definitions shared by the publisher and the read-only client."""

import json
from hashlib import sha256
from pathlib import Path
from typing import Literal, Self

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from asset_data.settings import get_settings

# Early rates snapshots spelled out the calendar alongside the observation frequency.
_LEGACY_DAILY_LABELS = {"Daily on Treasury business days", "Daily on New York Fed publication days"}


class FieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["string", "date", "time", "timestamp", "decimal", "integer", "list[string]"]
    nullable: bool = False
    # Accept notes from early v1 manifests without publishing them again.
    description: str | None = Field(default=None, exclude=True)
    unit: str | None = None


class PartitionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    layout: Literal["unpartitioned", "year", "year_month"] = "unpartitioned"
    date_field: str = "observation_date"


class DatasetDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dataset_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    version: int = Field(ge=1, strict=True)
    # Read historical display text without adding it to new contracts.
    legacy_name: str | None = Field(default=None, validation_alias="name", exclude=True)
    description: str | None = Field(default=None, exclude=True)
    frequency: str
    # Older pinned releases used primary_key. Only accept that spelling on input.
    business_key: list[str] = Field(
        min_length=1, validation_alias=AliasChoices("business_key", "primary_key")
    )
    fields: dict[str, FieldSpec]
    partition: PartitionPolicy = Field(default_factory=PartitionPolicy)
    config_root: Path = Field(default_factory=lambda: default_config_root(), exclude=True)

    @property
    def schema_hash(self) -> str:
        """Hash the resolved public schema independently of YAML and file layout."""
        schema = {
            "business_key": self.business_key,
            "frequency": "daily" if self.frequency in _LEGACY_DAILY_LABELS else self.frequency,
            "fields": {
                name: {"type": field.type, "nullable": field.nullable, "unit": field.unit}
                for name, field in self.fields.items()
            },
        }
        payload = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return sha256(payload.encode("utf-8")).hexdigest()

    @property
    def schema_id(self) -> str:
        return self.schema_hash[:8]

    @property
    def source_key(self) -> list[str]:
        """Track revisions separately until the reader applies mapping priority."""
        return [*self.business_key, "provider"]

    @property
    def source_fields(self) -> dict[str, FieldSpec]:
        """Internal rows also carry the source attached to their Parquet file."""
        return self.storage_fields | {
            "provider": FieldSpec(type="string"),
            "provider_code": FieldSpec(type="string"),
        }

    @property
    def measure(self) -> str:
        """The scalar rate used by the current source adapters and SQL aliases."""
        # Extra measures such as volume may precede the rate in field order.
        candidates = [name for name in ("rate_pct", "yield_pct") if name in self.fields]
        if not candidates:
            candidates = [name for name, field in self.fields.items() if field.unit]
        if len(candidates) != 1:
            raise ValueError("Scalar conversion requires one identifiable measure")
        return candidates[0]

    @property
    def storage_fields(self) -> dict[str, FieldSpec]:
        """Retain revision evidence alongside the public fields."""
        return self.fields | {
            "provider_vintage_date": FieldSpec(type="date", nullable=True),
            "revision_number": FieldSpec(type="integer", nullable=True),
        }

    @model_validator(mode="after")
    def validate_dimensions(self) -> Self:
        if len(self.storage_fields) != len(self.fields) + 2:
            raise ValueError("Reserved revision field")
        rate = self.fields[self.measure]
        if rate.type != "decimal" or rate.nullable or not rate.unit:
            raise ValueError("Rate datasets require a non-null decimal measure with a unit")
        if (
            self.version >= 2
            and {"provider", "provider_code", "curve_id", "unit"} & self.fields.keys()
        ):
            raise ValueError("Source and dataset metadata cannot be rate columns")
        if len(set(self.source_key)) != len(self.source_key):
            raise ValueError("Duplicate field in business key")
        for name in self.business_key:
            if name not in self.fields or self.fields[name].nullable:
                raise ValueError(f"Invalid business key field {name}")
        field = self.fields.get(self.partition.date_field)
        if field is None or field.type != "date" or field.nullable:
            raise ValueError("Partition date field must be a required date")
        return self


def default_config_root() -> Path:
    return get_settings().config_root.resolve()
