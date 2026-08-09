from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import BaseModel, ConfigDict, Field


class ProviderConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str
    name: str
    base_url: str | None = None
    auth_type: str = "none"
    license_note: str | None = None
    enabled: bool = True


class InstrumentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: str
    display_name_zh: str
    display_name_en: str
    asset_class: str
    instrument_type: str
    country: str | None = None
    region: str | None = None
    exchange: str | None = None
    currency: str | None = None
    base_currency: str | None = None
    quote_currency: str | None = None
    timezone: str = "UTC"
    trading_calendar: str | None = None
    unit: str | None = None
    price_type: str | None = None
    contract_type: str | None = None
    frequency: str = "daily"
    importance_tier: int = 1
    enabled: bool = True
    availability_status: str = "pending"
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class ProviderSymbolConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: str
    provider_id: str
    provider_symbol: str
    dataset: str
    priority: int = 100
    valid_from: Any = None
    valid_to: Any = None
    transform_json: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    verified_at: datetime | None = None
    notes: str | None = None


class Registry(BaseModel):
    providers: list[ProviderConfig]
    instruments: list[InstrumentConfig]
    mappings: list[ProviderSymbolConfig]

    @property
    def version(self) -> str:
        serialized = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]

    def mapping_for(
        self, instrument_id: str, provider_id: str | None = None
    ) -> ProviderSymbolConfig:
        candidates = [
            mapping
            for mapping in self.mappings
            if mapping.instrument_id == instrument_id
            and mapping.enabled
            and (provider_id is None or mapping.provider_id == provider_id)
        ]
        if not candidates:
            raise KeyError(f"No enabled mapping for {instrument_id}")
        return min(candidates, key=lambda mapping: (mapping.priority, mapping.provider_id))

    def instrument(self, instrument_id: str) -> InstrumentConfig:
        for instrument in self.instruments:
            if instrument.instrument_id == instrument_id:
                return instrument
        raise KeyError(f"Unknown instrument {instrument_id}")


def load_registry(config_root: Path) -> Registry:
    provider_document = _load_yaml(config_root / "providers.yaml")
    instrument_document = _load_yaml(config_root / "instruments.yaml")
    registry = Registry(
        providers=provider_document["providers"],
        instruments=instrument_document["instruments"],
        mappings=instrument_document.get("mappings", []),
    )
    _validate_references(registry)
    return registry


def registry_rows(
    registry: Registry,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    return (
        [provider.model_dump(mode="python") for provider in registry.providers],
        [instrument.model_dump(mode="python") for instrument in registry.instruments],
        [mapping.model_dump(mode="python") for mapping in registry.mappings],
    )


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        document = yaml.safe_load(handle)
    if not isinstance(document, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return cast(dict[str, Any], document)


def _validate_references(registry: Registry) -> None:
    provider_ids = {provider.provider_id for provider in registry.providers}
    instrument_ids = {instrument.instrument_id for instrument in registry.instruments}
    if len(provider_ids) != len(registry.providers):
        raise ValueError("Duplicate provider_id in registry")
    if len(instrument_ids) != len(registry.instruments):
        raise ValueError("Duplicate instrument_id in registry")
    for mapping in registry.mappings:
        if mapping.provider_id not in provider_ids:
            raise ValueError(f"Unknown provider in mapping: {mapping.provider_id}")
        if mapping.instrument_id not in instrument_ids:
            raise ValueError(f"Unknown instrument in mapping: {mapping.instrument_id}")
