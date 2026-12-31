"""Definitions shared by the publisher and the read-only client."""

from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from asset_data.settings import get_settings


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
    name: str
    # Accept notes from early v1 manifests without publishing them again.
    description: str | None = Field(default=None, exclude=True)
    frequency: str
    primary_key: list[str] = Field(min_length=1)
    fields: dict[str, FieldSpec]
    partition: PartitionPolicy = Field(default_factory=PartitionPolicy)
    config_root: Path = Field(default_factory=lambda: default_config_root(), exclude=True)

    @property
    def business_key(self) -> list[str]:
        """Keep competing providers separate until the client selects a source."""
        return [*self.primary_key, "provider"]

    @property
    def measure(self) -> str:
        return next(name for name, field in self.fields.items() if field.unit)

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
        measures = [field for field in self.fields.values() if field.unit]
        if len(measures) != 1 or measures[0].type != "decimal" or measures[0].nullable:
            raise ValueError("Rate datasets require one non-null decimal measure with a unit")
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
    return get_settings().config_root.resolve()
