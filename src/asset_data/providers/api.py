"""Capture every response, including failures and redirects, before retry or parsing."""

from collections.abc import Callable, Generator
from datetime import UTC, date, datetime
from typing import Any

import httpx

from asset_data.domain import RawResponse
from asset_data.metadata.providers import Provider
from asset_data.providers.base import AuthenticationError, request_windows
from asset_data.providers.fixtures import fixture_transport
from asset_data.providers.http import ResilientHttpClient, VintageUnavailable
from asset_data.providers.treasury import calendar_windows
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
    provider: Provider,
    resource: str,
    settings: Settings,
    start: date,
    end: date,
    archive: Callable[[bytes, datetime, dict[str, Any]], None],
    *,
    provider_symbol: str | None = None,
    fixture_time: datetime | None = None,
    transport: httpx.BaseTransport | None = None,
) -> Generator[RawResponse]:
    endpoint = provider.endpoint_for(resource)
    url = provider.base_url + endpoint.path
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
                "provider_symbol": provider_symbol,
                "observation_start": first,
                "observation_end": last,
            },
        )

    client = ResilientHttpClient(
        timeout_seconds=settings.http_timeout_seconds,
        attempts=settings.max_http_attempts,
        transport=fixture_transport(provider.provider_id, provider_symbol or resource, fixture_time)
        if fixture_time
        else transport,
        on_response=capture,
    )
    try:
        windows = (
            calendar_windows(start, end)
            if "{year}" in endpoint.params.values()
            else request_windows(provider.provider_id, start, end)
        )
        for first, last in windows:
            captured_at = None
            params = endpoint.parameters(resource, first, last)
            if provider.auth:
                key = "fixture" if fixture_time else settings.fred_api_key
                if not key:
                    raise AuthenticationError(f"{provider.auth.env} is required")
                params["api_key"] = key
            try:
                response = client.get(url, params=params)
            except VintageUnavailable:
                if provider.provider_id != "fred" or "output_type" not in params:
                    raise
                for field in ("realtime_start", "realtime_end", "output_type"):
                    params.pop(field, None)
                response = client.get(url, params=params)
            if captured_at is None:
                raise ValueError("No archive receipt for provider response")
            yield RawResponse(
                provider_id=provider.provider_id,
                dataset=resource,
                request_params={k: v for k, v in params.items() if k in _PUBLIC_PARAMETERS},
                content=response.content,
                http_status=response.status_code,
                content_type=response.headers.get("content-type"),
                fetched_at=captured_at,
                observation_start=first,
                observation_end=last,
            )
    finally:
        client.close()
