"""Compatibility imports for the original staging contract API."""

from asset_data.metadata.facts import fact_hash
from asset_data.metadata.models import (
    DatasetContract,
    FieldSpec,
    PartitionPolicy,
    default_config_root,
)
from asset_data.metadata.registry import load_contract
from asset_data.process.normalize import standardize_record
from asset_data.validate.contracts import validate_record

__all__ = [
    "DatasetContract",
    "FieldSpec",
    "PartitionPolicy",
    "default_config_root",
    "fact_hash",
    "load_contract",
    "standardize_record",
    "validate_record",
]
