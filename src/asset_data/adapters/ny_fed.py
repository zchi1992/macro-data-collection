from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from asset_data.adapters.base import ProviderSchemaError
from asset_data.adapters.http import ResilientHttpClient
from asset_data.domain import RawResponse, SeriesObservation, SeriesObservationBatch, VintageSource
from asset_data.registry.loader import InstrumentConfig, ProviderSymbolConfig


class NyFedAdapter:
    provider_id = "ny_fed"
    parser_version = "ny-fed-markets-json-v1"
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

    def fetch_history(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
        params: dict[str, str] = {
            "startDate": start.strftime("%Y-%m-%d"),
            "endDate": end.strftime("%Y-%m-%d"),
            "eventCodes": mapping.provider_symbol,
            "type": "rate",
        }
        response = self.client.get(self.endpoint, params=params)
        fetched_at = datetime.now(UTC)
        raw = RawResponse(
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
        try:
            raw_document: object = response.json()
            if not isinstance(raw_document, dict):
                raise ProviderSchemaError("NY Fed response must be an object")
            document = cast(dict[str, object], raw_document)
            rows = document.get("refRates")
            if not isinstance(rows, list):
                raise ProviderSchemaError("NY Fed response is missing refRates")
            records: list[SeriesObservation] = []
            missing: list[date] = []
            for unknown_row in cast(list[object], rows):
                if not isinstance(unknown_row, dict):
                    continue
                row = cast(dict[str, Any], unknown_row)
                if row.get("type") == "SOFR":
                    if "percentRate" in row and row["percentRate"] in (None, ""):
                        missing.append(date.fromisoformat(str(row.get("effectiveDate"))))
                        continue
                    records.append(self._normalize_row(row, mapping, instrument, fetched_at))
        except ProviderSchemaError as error:
            error.attach_raw(raw)
            raise
        except ValueError as error:
            raise ProviderSchemaError("NY Fed returned invalid JSON", raw_response=raw) from error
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

    def _normalize_row(
        self,
        row: dict[str, Any],
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        fetched_at: datetime,
    ) -> SeriesObservation:
        try:
            observation_date = datetime.strptime(str(row["effectiveDate"]), "%Y-%m-%d").date()
            value = Decimal(str(row["percentRate"]))
        except (KeyError, ValueError, InvalidOperation) as error:
            raise ProviderSchemaError(f"Invalid NY Fed reference-rate row: {row!r}") from error
        revision_raw = row.get("revisionIndicator")
        return SeriesObservation(
            instrument_id=instrument.instrument_id,
            provider_id=self.provider_id,
            provider_symbol=mapping.provider_symbol,
            observation_date=observation_date,
            value=value,
            unit=instrument.unit or "percent",
            frequency=instrument.frequency,
            available_at=fetched_at,
            revision_number=1 if revision_raw else None,
            vintage_source=VintageSource.INGESTION_SNAPSHOT,
            observed_at=fetched_at,
        )
