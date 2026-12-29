from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime

from asset_data.domain import RawResponse
from asset_data.metadata.references import ProviderSymbolConfig
from asset_data.providers.base import ProviderSchemaError
from asset_data.providers.http import ResilientHttpClient


def calendar_windows(start: date, end: date) -> Iterator[tuple[date, date]]:
    """The Treasury endpoint returns one full calendar year for every request."""
    for year in range(start.year, end.year + 1):
        yield max(start, date(year, 1, 1)), min(end, date(year, 12, 31))


class TreasuryProvider:
    provider_id = "us_treasury"
    endpoint = (
        "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
    )

    def __init__(self, *, client: ResilientHttpClient | None = None) -> None:
        self.client = client or ResilientHttpClient()

    def verify_credentials(self) -> None:
        return None

    def healthcheck(self) -> None:
        response = self.client.get(
            self.endpoint,
            params={
                "data": "daily_treasury_yield_curve",
                "field_tdr_date_value": datetime.now().year,
            },
        )
        if response.status_code != 200:
            raise ProviderSchemaError("Treasury healthcheck failed")

    def fetch_raw(
        self,
        mapping: ProviderSymbolConfig,
        start: date,
        end: date,
    ) -> RawResponse:
        if start.year != end.year:
            raise ValueError("Treasury requests must span a single calendar year")
        response = self.client.get(
            self.endpoint,
            params={"data": mapping.dataset, "field_tdr_date_value": start.year},
        )
        return RawResponse(
            provider_id=self.provider_id,
            dataset=mapping.dataset,
            request_params={"years": [start.year], "provider_symbol": mapping.provider_symbol},
            content=response.content,
            http_status=response.status_code,
            fetched_at=datetime.now(UTC),
            content_type=response.headers.get("content-type"),
            observation_start=start,
            observation_end=end,
        )
