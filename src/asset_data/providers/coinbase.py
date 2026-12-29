from __future__ import annotations

from datetime import UTC, date, datetime, time

from asset_data.domain import RawResponse
from asset_data.metadata.references import ProviderSymbolConfig
from asset_data.providers.base import AdapterError, ProviderSchemaError
from asset_data.providers.http import ResilientHttpClient


class CoinbaseProvider:
    provider_id = "coinbase"
    base_url = "https://api.exchange.coinbase.com"

    def __init__(self, *, client: ResilientHttpClient | None = None) -> None:
        self.client = client or ResilientHttpClient()

    def verify_credentials(self) -> None:
        return None

    def healthcheck(self) -> None:
        response = self.client.get(f"{self.base_url}/time")
        if "epoch" not in response.json():
            raise ProviderSchemaError("Unexpected Coinbase time response")

    def fetch_raw(
        self,
        mapping: ProviderSymbolConfig,
        start: date,
        end: date,
    ) -> RawResponse:
        if (end - start).days > 299:
            raise AdapterError("Coinbase candle requests must be chunked to at most 300 days")
        params: dict[str, str | int] = {
            "start": datetime.combine(start, time.min, tzinfo=UTC).isoformat(),
            "end": datetime.combine(end, time.max, tzinfo=UTC).isoformat(),
            "granularity": 86400,
        }
        response = self.client.get(
            f"{self.base_url}/products/{mapping.provider_symbol}/candles",
            params=params,
        )
        fetched_at = datetime.now(UTC)
        return RawResponse(
            provider_id=self.provider_id,
            dataset=mapping.dataset,
            request_params=params | {"product_id": mapping.provider_symbol},
            content=response.content,
            http_status=response.status_code,
            fetched_at=fetched_at,
            content_type=response.headers.get("content-type"),
            observation_start=start,
            observation_end=end,
        )
