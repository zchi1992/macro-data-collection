"""Source mappings and legacy reference rows for rate publication."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from asset_data.metadata.mappings import Dimensions, iter_sources
from asset_data.metadata.models import DatasetDefinition
from asset_data.metadata.providers import Provider, load_providers
from asset_data.metadata.registry import CURVE, FUNDING

# Preserve display labels in the release snapshot consumed by get_series_history.
_PROVIDER_LABELS = {
    "ny_fed": "Federal Reserve Bank of New York",
    "fred": "Federal Reserve Bank of St. Louis FRED/ALFRED",
    "us_treasury": "U.S. Department of the Treasury",
}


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
    importance_tier: int = 1  # Preserve legacy SQL rows and source snapshot hashes.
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


class SourceReferences(BaseModel):
    """Instrument and feed data embedded in the legacy and staging snapshots."""

    providers: list[ProviderConfig]
    instruments: list[InstrumentConfig]
    mappings: list[ProviderSymbolConfig]

    def validate_curve_coordinates(self) -> None:
        # The public curve key contains tenor, so two instruments cannot share it.
        coordinates: dict[tuple[int, str], str] = {}
        for mapping in self.mappings:
            target = mapping.transform_json
            if not mapping.enabled or target.get("dataset_id") != CURVE:
                continue
            version = target.get("version")
            tenor = target.get("tenor")
            if type(version) is not int or not isinstance(tenor, str) or not tenor.strip():
                raise ValueError(f"Missing curve version or tenor for {mapping.instrument_id}")
            owner = coordinates.setdefault((version, tenor), mapping.instrument_id)
            if owner != mapping.instrument_id:
                raise ValueError(f"Duplicate tenor {tenor} for {owner} and {mapping.instrument_id}")

    @property
    def version(self) -> str:
        serialized = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]

    def resource_mappings(self, provider: str, resource: str) -> list[ProviderSymbolConfig]:
        matches = [
            m
            for m in self.mappings
            if m.enabled and m.provider_id == provider and m.dataset == resource
        ]
        if not matches:
            raise ValueError(f"No admitted mapping for {provider}/{resource}")
        return matches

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
            raise KeyError(f"No admitted mapping for {instrument_id}")
        return min(candidates, key=lambda mapping: (mapping.priority, mapping.provider_id))

    def instrument(self, instrument_id: str) -> InstrumentConfig:
        for instrument in self.instruments:
            if instrument.instrument_id == instrument_id:
                return instrument
        raise KeyError(f"Unknown instrument {instrument_id}")


def _rate_instrument(definition: DatasetDefinition, point: Dimensions) -> InstrumentConfig:
    """Project the v2 rates dimensions into the stable IDs used by existing clients."""
    if definition.dataset_id == CURVE and point.tenor and point.instrument_id is None:
        tenor = point.tenor
        number = tenor[:-1]
        months = tenor.endswith("M")
        identifier = f"RATE_US_TSY_{tenor}"
        name = f"U.S. Treasury {number}-{'Month' if months else 'Year'}"
        label = f"美国国债{number}{'个月' if months else '年'}"
        kind = "government_yield"
    elif (
        definition.dataset_id == FUNDING
        and not point.tenor
        and (point.instrument_id or point.rate_type)
    ):
        identifier = point.instrument_id or f"RATE_US_{point.rate_type}"
        label = identifier.removeprefix("RATE_US_")
        name = "Secured Overnight Financing Rate" if label == "SOFR" else label
        kind = "reference_rate"
    else:
        raise ValueError(f"Invalid source dimensions for {definition.dataset_id}")
    return InstrumentConfig(
        instrument_id=identifier,
        display_name_zh=label,
        display_name_en=name,
        asset_class="rate",
        instrument_type=kind,
        country="US",
        currency="USD",
        unit=definition.fields[definition.measure].unit,
        availability_status="verified",
    )


def load_references(
    config_root: Path, providers: dict[str, Provider] | None = None
) -> SourceReferences:
    """Compile the selected mappings into the existing immutable snapshot format."""
    if providers is None:
        providers = load_providers(config_root)
    instruments: dict[str, InstrumentConfig] = {}
    mappings: list[ProviderSymbolConfig] = []
    seen: set[tuple[str, str]] = set()
    for definition, provider, source in iter_sources(config_root):
        for code, point in source.coordinates(definition).items():
            resource = source.resource or code
            if provider != "wind":
                if provider not in providers:
                    raise ValueError(f"Unknown provider {provider}")
                providers[provider].endpoint_for(resource)
            instrument = _rate_instrument(definition, point)
            identifier = instrument.instrument_id
            if (identifier, provider) in seen:
                raise ValueError(
                    f"Duplicate source for {provider}/{identifier} (tenor={point.tenor})"
                )
            seen.add((identifier, provider))
            if instruments.setdefault(identifier, instrument) != instrument:
                raise ValueError(f"Conflicting dimensions for {identifier}")
            transform: dict[str, Any] = {
                "dataset_id": definition.dataset_id,
                "version": definition.version,
                "fields": source.fields,
                "units": source.units,
            }
            if provider == "ny_fed":
                if not point.rate_type:
                    raise ValueError("NY Fed series require a rate_type selector")
                transform["rate_type"] = point.rate_type
            if point.tenor:
                transform["tenor"] = point.tenor
            if source.table:
                transform["value_field"] = source.table.value_field
            mappings.append(
                ProviderSymbolConfig(
                    instrument_id=identifier,
                    provider_id=provider,
                    dataset=resource,
                    provider_symbol=code,
                    priority=source.priority,
                    transform_json=transform,
                )
            )
    registry = SourceReferences(
        providers=[
            ProviderConfig(
                provider_id=p.provider_id,
                name=_PROVIDER_LABELS.get(p.provider_id, p.provider_id),
                base_url=p.base_url,
                auth_type=p.auth.type if p.auth else "none",
                license_note=p.license_note,
            )
            for p in providers.values()
        ]
        + [ProviderConfig(provider_id="wind", name="Wind manual export", enabled=False)],
        instruments=list(instruments.values()),
        mappings=mappings,
    )
    validate_references(registry)
    registry.validate_curve_coordinates()
    return registry


def validate_references(registry: SourceReferences) -> None:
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
