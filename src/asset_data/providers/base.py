from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta

from asset_data.domain import RawResponse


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


def request_windows(provider_id: str, start: date, end: date) -> Iterator[tuple[date, date]]:
    days = 299 if provider_id == "coinbase" else 365
    while start <= end:
        last = min(start + timedelta(days=days - 1), end)
        yield start, last
        start = last + timedelta(days=1)
