from __future__ import annotations

from datetime import UTC, date, datetime

from asset_data.domain import RawResponse
from asset_data.metadata.references import ProviderSymbolConfig
from asset_data.providers.base import ProviderSchemaError
from asset_data.providers.http import ResilientHttpClient


class EcbProvider:
    provider_id = "ecb"
    base_url = "https://data-api.ecb.europa.eu/service/data"

    def __init__(self, *, client: ResilientHttpClient | None = None) -> None:
        self.client = client or ResilientHttpClient()

    def verify_credentials(self) -> None:
        return None

    def healthcheck(self) -> None:
        response = self.client.get(
            f"{self.base_url}/EXR/D.USD.EUR.SP00.A",
            params={"startPeriod": date.today().isoformat(), "format": "csvdata"},
        )
        if response.status_code != 200:
            raise ProviderSchemaError("ECB healthcheck failed")

    def fetch_raw(
        self,
        mapping: ProviderSymbolConfig,
        start: date,
        end: date,
    ) -> RawResponse:
        dataflow, key = mapping.provider_symbol.split("/", maxsplit=1)
        params: dict[str, str] = {
            "startPeriod": start.isoformat(),
            "endPeriod": end.isoformat(),
            "format": "csvdata",
        }
        response = self.client.get(f"{self.base_url}/{dataflow}/{key}", params=params)
        fetched_at = datetime.now(UTC)
        return RawResponse(
            provider_id=self.provider_id,
            dataset=mapping.dataset,
            request_params=params | {"dataflow": dataflow, "key": key},
            content=response.content,
            http_status=response.status_code,
            fetched_at=fetched_at,
            content_type=response.headers.get("content-type"),
            observation_start=start,
            observation_end=end,
        )
