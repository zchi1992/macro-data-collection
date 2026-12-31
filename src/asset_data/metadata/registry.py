"""Resolve versioned business datasets without loading the instrument inventory."""

from collections.abc import Hashable
from pathlib import Path
from typing import Any, cast

import yaml

from asset_data.metadata.models import DatasetDefinition, default_config_root

CURVE = "us_treasury_par_yield_curve"
FUNDING = "us_overnight_rates"
_CATEGORIES = {"stocks", "indices", "commodities", "options", "rates", "fx", "economy"}
_REGIONS = {"cn", "us", "apac", "europe", "em", "global"}


class DatasetRegistry:
    def __init__(self, config_root: Path | None = None) -> None:
        self.root = (config_root or default_config_root()).resolve()
        self._definitions: dict[tuple[str, int], DatasetDefinition] = {}
        self._groups: dict[tuple[str, int], tuple[str, str]] = {}
        shared = read_document(self.root / "fields.yaml")
        for path in sorted((self.root / "datasets").rglob("*.yaml")):
            if path.stem not in _CATEGORIES:
                raise ValueError(f"Unknown dataset category in {path}")
            for region, entries in read_document(path).items():
                if region not in _REGIONS:
                    raise ValueError(f"Unknown dataset region {region} in {path}")
                for dataset_id, spec in _mapping(entries, path).items():
                    definition = _definition(dataset_id, spec, shared, self.root, path)
                    key = dataset_id, definition.version
                    if key in self._definitions:
                        raise ValueError(f"Duplicate dataset definition {key} at {path}")
                    self._definitions[key] = definition
                    self._groups[key] = path.stem, region

    def group(self, dataset_id: str) -> tuple[str, str]:
        """Return the current category and region independently of storage identity."""
        definition = self.get_dataset(dataset_id)
        return self._groups[dataset_id, definition.version]

    def list_datasets(self) -> tuple[str, ...]:
        return tuple(sorted({name for name, _ in self._definitions}))

    def get_dataset(self, dataset_id: str, version: int | None = None) -> DatasetDefinition:
        if version is None:
            version = max((v for name, v in self._definitions if name == dataset_id), default=0)
        if type(version) is not int or (dataset_id, version) not in self._definitions:
            raise ValueError(f"No admitted dataset for {dataset_id} v{version}")
        return self._definitions[dataset_id, version].model_copy(deep=True)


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
        document | {"dataset_id": dataset_id, "fields": fields, "config_root": root}
    )
