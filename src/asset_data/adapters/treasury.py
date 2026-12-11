from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree

from asset_data.adapters.base import ProviderSchemaError
from asset_data.adapters.http import ResilientHttpClient
from asset_data.domain import RawResponse, SeriesObservation, SeriesObservationBatch, VintageSource
from asset_data.registry.loader import InstrumentConfig, ProviderSymbolConfig


class TreasuryAdapter:
    provider_id = "us_treasury"
    parser_version = "treasury-atom-v1"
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

    def fetch_history(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
        years = list(range(start.year, end.year + 1))
        responses = [
            self.client.get(
                self.endpoint,
                params={"data": mapping.dataset, "field_tdr_date_value": year},
            )
            for year in years
        ]
        fetched_at = datetime.now(UTC)
        joined = b"\n".join(response.content for response in responses)
        raw = RawResponse(
            provider_id=self.provider_id,
            dataset=mapping.dataset,
            request_params={"years": years, "provider_symbol": mapping.provider_symbol},
            content=joined,
            http_status=200,
            fetched_at=fetched_at,
            content_type="application/xml",
            observation_start=start,
            observation_end=end,
        )
        records: list[SeriesObservation] = []
        missing: list[date] = []
        try:
            for response in responses:
                records.extend(
                    self._parse_document(
                        response.content,
                        mapping=mapping,
                        instrument=instrument,
                        start=start,
                        end=end,
                        fetched_at=fetched_at,
                        missing=missing,
                    )
                )
        except ProviderSchemaError as error:
            error.attach_raw(raw)
            raise
        records.sort(key=lambda item: item.observation_date)
        return SeriesObservationBatch(raw=raw, records=records, missing_periods=missing)

    def fetch_incremental(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
        return self.fetch_history(mapping, instrument, start, end)

    def _parse_document(
        self,
        content: bytes,
        *,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
        fetched_at: datetime,
        missing: list[date],
    ) -> list[SeriesObservation]:
        try:
            root = ElementTree.fromstring(content)
        except ElementTree.ParseError as error:
            raise ProviderSchemaError("Invalid Treasury XML") from error
        records: list[SeriesObservation] = []
        for properties in root.findall(".//{*}properties"):
            fields = {child.tag.rsplit("}", 1)[-1]: child.text for child in properties}
            date_raw = fields.get("NEW_DATE") or fields.get("Date")
            value_raw = fields.get(mapping.provider_symbol)
            if not date_raw:
                continue
            try:
                observation_date = datetime.fromisoformat(date_raw.replace("Z", "+00:00")).date()
                if not start <= observation_date <= end:
                    continue
                if value_raw in (None, ""):
                    missing.append(observation_date)
                    continue
                value = Decimal(value_raw)
            except (ValueError, InvalidOperation) as error:
                raise ProviderSchemaError(f"Invalid Treasury row: {fields!r}") from error
            records.append(
                SeriesObservation(
                    instrument_id=instrument.instrument_id,
                    provider_id=self.provider_id,
                    provider_symbol=mapping.provider_symbol,
                    observation_date=observation_date,
                    value=value,
                    unit=instrument.unit or "percent",
                    frequency=instrument.frequency,
                    available_at=fetched_at,
                    vintage_source=VintageSource.INGESTION_SNAPSHOT,
                    observed_at=fetched_at,
                )
            )
        return records
