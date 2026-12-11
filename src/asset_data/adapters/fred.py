from __future__ import annotations

from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from asset_data.adapters.base import AuthenticationError, ProviderSchemaError
from asset_data.adapters.http import ResilientHttpClient
from asset_data.domain import (
    RawResponse,
    SeriesObservation,
    SeriesObservationBatch,
    VintageSource,
)
from asset_data.registry.loader import InstrumentConfig, ProviderSymbolConfig


class FredAdapter:
    provider_id = "fred"
    parser_version = "fred-json-v1"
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

    def fetch_history(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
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
        except Exception as error:
            if not (self.include_vintages and "does not exist in alfred" in str(error).lower()):
                raise
            params.pop("realtime_start", None)
            params.pop("realtime_end", None)
            params.pop("output_type", None)
            response = self.client.get(self.endpoint, params=params)
        # Some valid FRED series (for example SP500) are not distributed by ALFRED.
        # Retry those series as ordinary FRED observations instead of quarantining them.
        if self.include_vintages and response.status_code == 400:
            message = response.text.lower()
            if "does not exist in alfred" in message:
                params.pop("realtime_start", None)
                params.pop("realtime_end", None)
                params.pop("output_type", None)
                response = self.client.get(self.endpoint, params=params)
        fetched_at = datetime.now(UTC)
        raw = RawResponse(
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
        try:
            raw_document: object = response.json()
            if not isinstance(raw_document, dict):
                raise ProviderSchemaError("FRED response must be an object")
            document = cast(dict[str, object], raw_document)
            observations = document.get("observations")
            if not isinstance(observations, list):
                raise ProviderSchemaError("FRED response is missing observations")
            records: list[SeriesObservation] = []
            missing: set[date] = set()
            for unknown_item in cast(list[object], observations):
                if not isinstance(unknown_item, dict):
                    raise ProviderSchemaError("FRED observation must be an object")
                item = cast(dict[str, Any], unknown_item)
                parsed = self._normalize_item(
                    item, mapping, instrument, fetched_at, official_vintages="output_type" in params
                )
                if parsed is not None:
                    records.append(parsed)
                else:
                    missing.add(date.fromisoformat(str(item.get("date"))))
        except ProviderSchemaError as error:
            error.attach_raw(raw)
            raise
        except ValueError as error:
            raise ProviderSchemaError("FRED returned invalid JSON", raw_response=raw) from error
        records.sort(
            key=lambda record: (
                record.observation_date,
                record.provider_vintage_date or date.min,
            )
        )
        return SeriesObservationBatch(raw=raw, records=records, missing_periods=sorted(missing))

    def fetch_incremental(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
        previous = self.include_vintages
        self.include_vintages = False
        try:
            return self.fetch_history(mapping, instrument, start, end)
        finally:
            self.include_vintages = previous

    def _normalize_item(
        self,
        item: dict[str, Any],
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        fetched_at: datetime,
        *,
        official_vintages: bool,
    ) -> SeriesObservation | None:
        raw_value = item.get("value")
        if raw_value in (None, "."):
            return None
        try:
            value = Decimal(str(raw_value))
            observation_date = date.fromisoformat(str(item["date"]))
        except (InvalidOperation, KeyError, ValueError) as error:
            raise ProviderSchemaError(f"Invalid FRED observation: {item!r}") from error
        realtime_start_raw = item.get("realtime_start") if official_vintages else None
        provider_vintage_date = (
            date.fromisoformat(str(realtime_start_raw)) if realtime_start_raw else None
        )
        if provider_vintage_date:
            available_at = datetime.combine(provider_vintage_date, time.min, tzinfo=UTC)
            vintage_source = VintageSource.PROVIDER
        else:
            available_at = fetched_at
            vintage_source = VintageSource.INGESTION_SNAPSHOT
        return SeriesObservation(
            instrument_id=instrument.instrument_id,
            provider_id=self.provider_id,
            provider_symbol=mapping.provider_symbol,
            observation_date=observation_date,
            value=value,
            unit=instrument.unit or "unknown",
            frequency=instrument.frequency,
            available_at=available_at,
            provider_vintage_date=provider_vintage_date,
            vintage_source=vintage_source,
            observed_at=fetched_at,
        )
