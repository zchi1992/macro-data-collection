"""Capture every response, including failures and redirects, before retry or parsing."""

from collections.abc import Callable, Generator
from datetime import UTC, date, datetime
from typing import Any

import httpx

from asset_data.domain import RawResponse
from asset_data.metadata.references import ProviderSymbolConfig
from asset_data.providers.base import request_windows
from asset_data.providers.coinbase import CoinbaseProvider
from asset_data.providers.ecb import EcbProvider
from asset_data.providers.fixtures import fixture_transport
from asset_data.providers.fred import FredProvider
from asset_data.providers.http import ResilientHttpClient
from asset_data.providers.ny_fed import NyFedProvider
from asset_data.providers.treasury import TreasuryProvider, calendar_windows
from asset_data.settings import Settings

# Retain only documented non-secret parameters, even if redirected to a signed URL.
_PUBLIC_PARAMETERS = {
    "data",
    "field_tdr_date_value",
    "start",
    "end",
    "granularity",
    "startDate",
    "endDate",
    "eventCodes",
    "type",
    "startPeriod",
    "endPeriod",
    "format",
    "series_id",
    "file_type",
    "observation_start",
    "observation_end",
    "sort_order",
    "limit",
    "realtime_start",
    "realtime_end",
    "output_type",
}


def fetch_responses(
    mapping: ProviderSymbolConfig,
    settings: Settings,
    start: date,
    end: date,
    archive: Callable[[bytes, datetime, dict[str, Any]], None],
    *,
    fixture_time: datetime | None = None,
    transport: httpx.BaseTransport | None = None,
) -> Generator[RawResponse]:
    captured_at: datetime | None = None

    def capture(response: httpx.Response) -> None:
        nonlocal captured_at
        url: httpx.URL = response.request.extensions["source_url"]
        body = response.read()
        captured_at = fixture_time or datetime.now(UTC)
        archive(
            body,
            captured_at,
            {
                "http_status": response.status_code,
                "content_type": response.headers.get("content-type"),
                "request_host": url.host,
                "request_path": url.path,
                "request_params": {k: v for k, v in url.params.items() if k in _PUBLIC_PARAMETERS},
                "instrument_id": mapping.instrument_id,
                "provider_symbol": mapping.provider_symbol,
                "observation_start": first,
                "observation_end": last,
            },
        )

    client = ResilientHttpClient(
        timeout_seconds=settings.http_timeout_seconds,
        attempts=settings.max_http_attempts,
        transport=fixture_transport(mapping, fixture_time) if fixture_time else transport,
        on_response=capture,
    )
    try:
        providers = {
            "ecb": EcbProvider(client=client),
            "ny_fed": NyFedProvider(client=client),
            "us_treasury": TreasuryProvider(client=client),
            "coinbase": CoinbaseProvider(client=client),
            "fred": FredProvider(
                "fixture" if fixture_time else settings.fred_api_key, client=client
            ),
        }
        provider = providers[mapping.provider_id]
        windows = (
            calendar_windows(start, end)
            if isinstance(provider, TreasuryProvider)
            else request_windows(mapping.provider_id, start, end)
        )
        for first, last in windows:
            captured_at = None
            raw = provider.fetch_raw(mapping, first, last)
            if captured_at is None:
                raise ValueError("No archive receipt for provider response")
            yield raw.model_copy(update={"fetched_at": captured_at})
    finally:
        client.close()
