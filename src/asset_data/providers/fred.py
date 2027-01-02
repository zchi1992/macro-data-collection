from __future__ import annotations

from datetime import UTC, date, datetime

from asset_data.domain import RawResponse
from asset_data.metadata.references import ProviderSymbolConfig
from asset_data.providers.base import AuthenticationError, ProviderSchemaError
from asset_data.providers.http import ResilientHttpClient, VintageUnavailable


class FredProvider:
    provider_id = "fred"
    endpoint = "https://api.stlouisfed.org/fred/series/observations"

    def __init__(
        self,
        api_key: str | None,
        *,
        client: ResilientHttpClient | None = None,
        include_vintages: bool = True,
    ) -> None:
        self.api_key = api_key
        self.client = client or ResilientHttpClient()
        self.include_vintages = include_vintages

    def verify_credentials(self) -> None:
        if not self.api_key:
            raise AuthenticationError("ASSET_DATA_FRED_API_KEY is required")
        response = self.client.get(
            "https://api.stlouisfed.org/fred/series",
            params={"series_id": "SOFR", "api_key": self.api_key, "file_type": "json"},
        )
        if "seriess" not in response.json():
            raise ProviderSchemaError("Unexpected FRED credential-check response")

    def healthcheck(self) -> None:
        self.verify_credentials()

    def fetch_raw(
        self,
        mapping: ProviderSymbolConfig,
        start: date,
        end: date,
    ) -> RawResponse:
        if not self.api_key:
            raise AuthenticationError("ASSET_DATA_FRED_API_KEY is required")
        params: dict[str, str | int] = {
            "series_id": mapping.provider_symbol,
            "api_key": self.api_key,
            "file_type": "json",
            "observation_start": start.isoformat(),
            "observation_end": end.isoformat(),
            "sort_order": "asc",
            "limit": 100000,
        }
        if self.include_vintages:
            params.update(
                realtime_start="1776-07-04",
                realtime_end="9999-12-31",
                output_type=1,
            )
        try:
            response = self.client.get(self.endpoint, params=params)
        except VintageUnavailable:
            if not self.include_vintages:
                raise
            for key in ("realtime_start", "realtime_end", "output_type"):
                params.pop(key)
            response = self.client.get(self.endpoint, params=params)
        fetched_at = datetime.now(UTC)
        return RawResponse(
            provider_id=self.provider_id,
            dataset=mapping.dataset,
            request_params={key: value for key, value in params.items() if key != "api_key"},
            content=response.content,
            http_status=response.status_code,
            fetched_at=fetched_at,
            content_type=response.headers.get("content-type"),
            observation_start=start,
            observation_end=end,
        )
