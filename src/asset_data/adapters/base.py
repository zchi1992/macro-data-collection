from __future__ import annotations

from datetime import date
from typing import Protocol, runtime_checkable

from asset_data.domain import MarketBarBatch, SeriesObservationBatch
from asset_data.providers.base import (
    AdapterError,
    AuthenticationError,
    ProviderSchemaError,
    RateLimitError,
    request_windows,
)
from asset_data.registry.loader import InstrumentConfig, ProviderSymbolConfig

__all__ = [
    "AdapterError",
    "AuthenticationError",
    "Batch",
    "ProviderAdapter",
    "ProviderSchemaError",
    "RateLimitError",
    "request_windows",
]

Batch = MarketBarBatch | SeriesObservationBatch


@runtime_checkable
class ProviderAdapter(Protocol):
    provider_id: str
    parser_version: str

    def verify_credentials(self) -> None: ...

    def healthcheck(self) -> None: ...

    def fetch_history(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> Batch: ...

    def fetch_incremental(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> Batch:
        return self.fetch_history(mapping, instrument, start, end)
