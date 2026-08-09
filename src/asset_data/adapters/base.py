from __future__ import annotations

from datetime import date
from typing import Protocol, runtime_checkable

from asset_data.domain import MarketBarBatch, RawResponse, SeriesObservationBatch
from asset_data.registry.loader import InstrumentConfig, ProviderSymbolConfig


class AdapterError(RuntimeError):
    pass


class AuthenticationError(AdapterError):
    pass


class RateLimitError(AdapterError):
    pass


class ProviderSchemaError(AdapterError):
    def __init__(self, message: str, *, raw_response: RawResponse | None = None) -> None:
        super().__init__(message)
        self.raw_response = raw_response

    def attach_raw(self, raw_response: RawResponse) -> ProviderSchemaError:
        self.raw_response = raw_response
        return self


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
