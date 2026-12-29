"""PostgreSQL compatibility names and rows for the legacy registry sync."""

from typing import Any

from asset_data.metadata.references import (
    InstrumentConfig,
    ProviderConfig,
    ProviderSymbolConfig,
    SourceReferences,
    load_references,
)

Registry = SourceReferences
load_registry = load_references

__all__ = [
    "InstrumentConfig",
    "ProviderConfig",
    "ProviderSymbolConfig",
    "Registry",
    "load_registry",
    "registry_rows",
]


def registry_rows(
    registry: Registry,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    return (
        [provider.model_dump(mode="python") for provider in registry.providers],
        [instrument.model_dump(mode="python") for instrument in registry.instruments],
        [mapping.model_dump(mode="python") for mapping in registry.mappings],
    )
