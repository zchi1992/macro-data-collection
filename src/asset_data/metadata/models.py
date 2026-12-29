"""Definitions shared by the publisher and the read-only client."""

from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from asset_data.settings import get_settings


class FieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["string", "date", "time", "timestamp", "decimal", "integer", "list[string]"]
    nullable: bool = False
    description: str | None = None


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
    return get_settings().config_root.resolve()
