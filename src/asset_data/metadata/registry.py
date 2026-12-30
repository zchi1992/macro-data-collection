"""Resolve versioned business datasets without loading the instrument inventory."""

from pathlib import Path
from typing import Any, cast

import yaml

from asset_data.metadata.models import DatasetDefinition, default_config_root

CURVE = "us_treasury_par_yield_curve"
FUNDING = "us_overnight_rates"


class DatasetRegistry:
    def __init__(self, config_root: Path | None = None) -> None:
        self.root = (config_root or default_config_root()).resolve()
        self._definitions = _definitions(self.root)

    def list_datasets(self) -> tuple[str, ...]:
        return tuple(sorted({name for name, _ in self._definitions}))

    def get_dataset(self, dataset_id: str, version: int | None = None) -> DatasetDefinition:
        if version is None:
            version = max((v for name, v in self._definitions if name == dataset_id), default=0)
        if type(version) is not int or (dataset_id, version) not in self._definitions:
            raise ValueError(f"No admitted dataset for {dataset_id} v{version}")
        return self._definitions[dataset_id, version].model_copy(deep=True)


def _document(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected a mapping in {path}")
    return cast(dict[str, Any], data)


def _definitions(root: Path) -> dict[tuple[str, int], DatasetDefinition]:
    shared = _document(root / "fields.yaml")
    result: dict[tuple[str, int], DatasetDefinition] = {}
    for path in sorted((root / "datasets").rglob("*.yaml")):
        document = _document(path)
        if not isinstance(document.get("fields"), dict):
            raise ValueError(f"Expected a fields mapping in {path}")
        fields: dict[str, Any] = document["fields"]
        for name, spec in fields.items():
            if isinstance(spec, dict) and "ref" in spec:
                if len(cast(dict[str, Any], spec)) != 1 or not isinstance(spec["ref"], str):
                    raise ValueError(f"Invalid field reference for {name} in {path}")
                ref = spec["ref"]
                if ref not in shared:
                    raise ValueError(f"Unknown shared field {ref} in {path}")
                fields[name] = shared[ref]
        definition = DatasetDefinition.model_validate(document | {"config_root": root})
        key = definition.dataset_id, definition.version
        if key in result:
            raise ValueError(f"Duplicate dataset definition {key} at {path}")
        result[key] = definition
    return result
