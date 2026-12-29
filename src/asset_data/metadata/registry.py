"""Discover and resolve dataset contracts independently of source reference data."""

import re
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

import yaml

from asset_data.metadata.datasets.markets import MARKETS
from asset_data.metadata.datasets.rates import RATES
from asset_data.metadata.models import DatasetContract, FieldSpec, default_config_root

DOMAIN_VIEWS = MappingProxyType({**RATES, **MARKETS})


class DatasetRegistry:
    def __init__(self, config_root: Path | None = None) -> None:
        self.root = (config_root or default_config_root()).resolve()

    def list_datasets(self) -> tuple[str, ...]:
        names = {
            path.parent.name
            for path in (self.root / "contracts").glob("*/v*.yaml")
            if re.fullmatch(r"v[1-9][0-9]*", path.stem)
            and re.fullmatch(r"[a-z][a-z0-9_]*", path.parent.name)
        }
        return tuple(sorted(names))

    def get_dataset(self, dataset_id: str, version: int) -> DatasetContract:
        return load_contract(dataset_id, version, config_root=self.root)


def _document(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected a mapping in {path}")
    return cast(dict[str, Any], data)


@lru_cache(maxsize=16)
def _shared_fields(root: Path) -> dict[str, Any]:
    return _document(root / "contracts" / "fields.yaml")


def shared_field(name: str) -> dict[str, Any]:
    """Describe a shared output field introduced by a domain view."""
    field = _shared_fields(default_config_root())[name]
    return FieldSpec.model_validate(field).model_dump()


def load_contract(
    dataset_id: str, version: int, *, config_root: Path | None = None
) -> DatasetContract:
    """Load the specifically requested revision, including from an installed wheel."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", dataset_id) or type(version) is not int or version < 1:
        raise ValueError("Invalid contract identifier or version")
    root = (config_root or default_config_root()).resolve()
    return _load_contract(root, dataset_id, version).model_copy(deep=True)


@lru_cache(maxsize=64)
def _load_contract(root: Path, dataset_id: str, version: int) -> DatasetContract:
    path = root / "contracts" / dataset_id / f"v{version}.yaml"
    if not path.is_file():
        raise ValueError(f"No admitted contract for {dataset_id} v{version}")
    document = _document(path)
    fields: dict[str, Any] = document["fields"]
    shared: dict[str, Any] | None = None
    for name, spec in fields.items():
        if isinstance(spec, dict) and "ref" in spec:
            if len(cast(dict[str, Any], spec)) != 1 or not isinstance(spec["ref"], str):
                raise ValueError(f"Invalid field reference for {name} in {path}")
            if shared is None:
                shared = _shared_fields(root)
            ref = spec["ref"]
            if ref not in shared:
                raise ValueError(f"Unknown shared field {ref} in {path}")
            fields[name] = shared[ref]
    contract = DatasetContract.model_validate(document | {"config_root": root})
    if (contract.dataset_id, contract.version) != (dataset_id, version):
        raise ValueError(f"Contract identity disagrees with {path}")
    return contract
