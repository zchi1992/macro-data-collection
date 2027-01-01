"""Resolve the current definition of each dataset by ID."""

from collections.abc import Hashable
from pathlib import Path
from typing import Any, cast

import yaml

from asset_data.metadata.models import DatasetDefinition, default_config_root

CURVE = "us_treasury_par_yield_curve"
FUNDING = "us_overnight_rates"
# Rates v2 stores source information in Parquet metadata. Each schema has its own hash.
_RATES_FORMAT_VERSION = 2
_CATEGORIES = {"stocks", "indices", "commodities", "options", "rates", "fx", "economy"}
_REGIONS = {"cn", "us", "apac", "europe", "em", "global"}


class DatasetRegistry:
    def __init__(self, config_root: Path | None = None) -> None:
        self.root = (config_root or default_config_root()).resolve()
        self._definitions: dict[str, DatasetDefinition] = {}
        self._groups: dict[str, tuple[str, str]] = {}
        shared = read_document(self.root / "fields.yaml")
        for path in sorted((self.root / "datasets").rglob("*.yaml")):
            if path.stem not in _CATEGORIES:
                raise ValueError(f"Unknown dataset category in {path}")
            for region, entries in read_document(path).items():
                if region not in _REGIONS:
                    raise ValueError(f"Unknown dataset region {region} in {path}")
                for dataset_id, spec in _mapping(entries, path).items():
                    definition = _definition(dataset_id, spec, shared, self.root, path)
                    if dataset_id in self._definitions:
                        raise ValueError(f"Duplicate dataset definition {dataset_id} at {path}")
                    self._definitions[dataset_id] = definition
                    self._groups[dataset_id] = path.stem, region

    def group(self, dataset_id: str) -> tuple[str, str]:
        """Return the current category and region independently of storage identity."""
        if dataset_id not in self._groups:
            raise ValueError(f"No admitted dataset for {dataset_id}")
        return self._groups[dataset_id]

    def list_datasets(self) -> tuple[str, ...]:
        return tuple(sorted(self._definitions))

    def get_dataset(self, dataset_id: str, version: int | None = None) -> DatasetDefinition:
        definition = self._definitions.get(dataset_id)
        if definition is None:
            raise ValueError(f"No admitted dataset for {dataset_id}")
        if version is not None and (type(version) is not int or version != definition.version):
            raise ValueError(f"No admitted dataset for {dataset_id} version {version}")
        return definition.model_copy(deep=True)


class _UniqueLoader(yaml.SafeLoader):
    """Prevent an accidental repeated region, dataset or field from overwriting data."""

    def construct_mapping(
        self, node: yaml.MappingNode, deep: bool = False
    ) -> dict[Hashable, Any]:
        mapping = super().construct_mapping(node, deep=deep)
        if len(mapping) != len(node.value):
            raise ValueError(f"Duplicate YAML key near {node.start_mark}")
        return mapping


def _mapping(value: Any, path: Path) -> dict[str, Any]:
    if not isinstance(value, dict) or not value:
        raise ValueError(f"Expected a non-empty mapping in {path}")
    data = cast(dict[str, Any], value)
    if any(type(key) is not str or not key.strip() for key in data):
        raise ValueError(f"Expected string keys in {path}")
    return data


def read_document(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as stream:
        return _mapping(yaml.load(stream, Loader=_UniqueLoader), path)


def _definition(
    dataset_id: str, spec: Any, shared: dict[str, Any], root: Path, path: Path
) -> DatasetDefinition:
    document = _mapping(spec, path)
    if "dataset_id" in document:
        raise ValueError(f"Use the mapping key for dataset_id in {path}")
    if "version" in document:
        raise ValueError(f"Remove version from {dataset_id} in {path}. Schema IDs are derived.")
    if "name" in document:
        raise ValueError(f"Move the name of {dataset_id} to docs/datasets/descriptions.yaml")
    if not isinstance(document.get("fields"), dict):
        raise ValueError(f"Expected a fields mapping in {path}")
    fields = _mapping(document["fields"], path).copy()
    for name, field in fields.items():
        if isinstance(field, dict) and "ref" in field:
            if len(cast(dict[str, Any], field)) != 1 or not isinstance(field["ref"], str):
                raise ValueError(f"Invalid field reference for {name} in {path}")
            ref = field["ref"]
            if ref not in shared:
                raise ValueError(f"Unknown shared field {ref} in {path}")
            fields[name] = shared[ref]
    return DatasetDefinition.model_validate(
        document
        | {
            "dataset_id": dataset_id,
            "version": _RATES_FORMAT_VERSION,
            "fields": fields,
            "config_root": root,
        }
    )
