"""Resolve dataset-centric source mappings against the selected output definition."""

from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from asset_data.metadata.models import DatasetDefinition
from asset_data.metadata.registry import CURVE, FUNDING, DatasetRegistry, read_document

type Name = Annotated[str, StringConstraints(pattern=r"^\S(?:.*\S)?$")]


class Dimensions(BaseModel, extra="forbid"):
    tenor: str | None = Field(default=None, pattern=r"^[1-9][0-9]*[MY]$")
    instrument_id: Name | None = None
    rate_type: Name | None = None


class Table(BaseModel, extra="forbid"):
    value_field: Name
    columns: dict[Name, Dimensions] = Field(min_length=1)


class SourceMapping(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    resource: Name | None = None
    priority: int = Field(ge=0)
    fields: dict[Name, Name]
    units: dict[Name, Literal["percent", "basis_points", "fraction"]]
    series: dict[Name, Dimensions] | None = Field(default=None, min_length=1)
    table: Table | None = None

    def coordinates(self, definition: DatasetDefinition) -> dict[str, Dimensions]:
        measure = definition.measure
        if self.units.keys() != {measure} or definition.fields[measure].unit != "percent":
            raise ValueError(f"Invalid source or target units for {measure}")
        if len(set(self.fields.values())) != len(self.fields):
            raise ValueError("Mapping fields must reference distinct source columns")
        if self.series is not None and self.table is None:
            if self.fields.keys() != {"observation_date", measure}:
                raise ValueError(f"Series requires observation_date and {measure}")
            return self.series
        if self.table is not None and self.series is None:
            if self.fields.keys() != {"observation_date"} or self.table.value_field != measure:
                raise ValueError(f"Table requires observation_date and a {measure} column group")
            if self.fields["observation_date"] in self.table.columns:
                raise ValueError("The observation date cannot be a measure column")
            return self.table.columns
        raise ValueError("Specify exactly one of series and table")


class DatasetMapping(BaseModel, extra="forbid"):
    version: int = Field(strict=True, ge=1)
    sources: dict[Name, SourceMapping] = Field(min_length=1)


def iter_sources(
    root: Path,
) -> Iterator[tuple[DatasetDefinition, str, SourceMapping]]:
    registry = DatasetRegistry(root)
    seen: set[str] = set()
    for path in sorted((root / "mappings").rglob("*.yaml")):
        for name, spec in read_document(path).items():
            if name in seen:
                raise ValueError(f"Duplicate mapping for {name} in {path}")
            seen.add(name)
            entry = DatasetMapping.model_validate(spec)
            definition = registry.get_dataset(name, entry.version)
            if registry.group(name)[0] != path.stem:
                raise ValueError(f"Mapping category does not match {name} in {path}")
            for provider, source in entry.sources.items():
                if provider == "fred":
                    if source.resource is not None:
                        raise ValueError("FRED series keys already identify raw resources")
                elif not source.resource:
                    raise ValueError(f"Missing resource for {provider}")
                if provider == "wind" and source.resource != "manual_export":
                    raise ValueError("Only reviewed Wind file imports are supported")
                if provider == "us_treasury" and (name != CURVE or not source.table):
                    raise ValueError("Treasury requires a yield curve table")
                if provider == "ny_fed" and (name != FUNDING or not source.series):
                    raise ValueError("NY Fed requires a funding rate series")
                if provider in {"fred", "wind"} and not source.series:
                    raise ValueError(f"{provider} requires a series mapping")
                yield definition, provider, source
    missing = set(registry.list_datasets()) - seen
    if missing:
        raise ValueError(f"Missing source mappings for {sorted(missing)}")
