from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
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


def request_windows(provider_id: str, start: date, end: date) -> Iterator[tuple[date, date]]:
    days = 299 if provider_id == "coinbase" else 365
    while start <= end:
        last = min(start + timedelta(days=days - 1), end)
        yield start, last
        start = last + timedelta(days=1)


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
