"""PostgreSQL compatibility names and rows for the legacy registry sync."""

from pathlib import Path
from typing import Any

from asset_data.metadata.references import (
    InstrumentConfig,
    ProviderConfig,
    ProviderSymbolConfig,
    SourceReferences,
    validate_references,
)
from asset_data.metadata.registry import read_document

Registry = SourceReferences

__all__ = [
    "InstrumentConfig",
    "ProviderConfig",
    "ProviderSymbolConfig",
    "Registry",
    "load_registry",
    "registry_rows",
]


def load_registry(config_root: Path) -> Registry:
    """Load the frozen SQL seed independently of current dataset admission."""
    seed = read_document(Path(__file__).with_name("postgres_seed.yaml"))
    registry = Registry(
        providers=read_document(Path(__file__).with_name("postgres_providers.yaml"))["providers"],
        instruments=seed["instruments"],
        mappings=seed["mappings"],
    )
    validate_references(registry)
    return registry


def registry_rows(
    registry: Registry,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    return (
        [provider.model_dump(mode="python") for provider in registry.providers],
        [instrument.model_dump(mode="python") for instrument in registry.instruments],
        [mapping.model_dump(mode="python") for mapping in registry.mappings],
    )
