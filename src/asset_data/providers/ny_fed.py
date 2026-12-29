from __future__ import annotations

from datetime import UTC, date, datetime

from asset_data.domain import RawResponse
from asset_data.metadata.references import ProviderSymbolConfig
from asset_data.providers.base import ProviderSchemaError
from asset_data.providers.http import ResilientHttpClient


class NyFedProvider:
    provider_id = "ny_fed"
    endpoint = "https://markets.newyorkfed.org/api/rates/all/search.json"

    def __init__(self, *, client: ResilientHttpClient | None = None) -> None:
        self.client = client or ResilientHttpClient()

    def verify_credentials(self) -> None:
        return None

    def healthcheck(self) -> None:
        today = date.today()
        response = self.client.get(
            self.endpoint,
            params={
                "startDate": today.replace(day=1).strftime("%Y-%m-%d"),
                "endDate": today.strftime("%Y-%m-%d"),
                "eventCodes": "525",
                "type": "rate",
            },
        )
        if "refRates" not in response.json():
            raise ProviderSchemaError("Unexpected NY Fed response")

    def fetch_raw(
        self,
        mapping: ProviderSymbolConfig,
        start: date,
        end: date,
    ) -> RawResponse:
        params: dict[str, str] = {
            "startDate": start.strftime("%Y-%m-%d"),
            "endDate": end.strftime("%Y-%m-%d"),
            "eventCodes": mapping.provider_symbol,
            "type": "rate",
        }
        response = self.client.get(self.endpoint, params=params)
        fetched_at = datetime.now(UTC)
        return RawResponse(
            provider_id=self.provider_id,
            dataset=mapping.dataset,
            request_params=params,
            content=response.content,
            http_status=response.status_code,
            fetched_at=fetched_at,
            content_type=response.headers.get("content-type"),
            observation_start=start,
            observation_end=end,
        )
