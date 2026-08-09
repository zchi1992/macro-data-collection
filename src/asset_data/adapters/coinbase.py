from __future__ import annotations

from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any, cast

from asset_data.adapters.base import AdapterError, ProviderSchemaError
from asset_data.adapters.http import ResilientHttpClient
from asset_data.domain import MarketBar, MarketBarBatch, RawResponse
from asset_data.registry.loader import InstrumentConfig, ProviderSymbolConfig


class CoinbaseAdapter:
    provider_id = "coinbase"
    parser_version = "coinbase-candles-v1"
    base_url = "https://api.exchange.coinbase.com"

    def __init__(self, *, client: ResilientHttpClient | None = None) -> None:
        self.client = client or ResilientHttpClient()

    def verify_credentials(self) -> None:
        return None

    def healthcheck(self) -> None:
        response = self.client.get(f"{self.base_url}/time")
        if "epoch" not in response.json():
            raise ProviderSchemaError("Unexpected Coinbase time response")

    def fetch_history(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> MarketBarBatch:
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
        raw = RawResponse(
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
        try:
            raw_document: object = response.json()
            if not isinstance(raw_document, list):
                raise ProviderSchemaError("Coinbase candles response must be a list")
            document = cast(list[object], raw_document)
            records: list[MarketBar] = []
            for unknown_row in document:
                if not isinstance(unknown_row, list):
                    raise ProviderSchemaError(f"Unexpected Coinbase candle: {unknown_row!r}")
                row_objects = cast(list[object], unknown_row)
                if len(row_objects) < 6:
                    raise ProviderSchemaError(f"Unexpected Coinbase candle: {unknown_row!r}")
                row = cast(list[Any], row_objects)
                bar_time = datetime.fromtimestamp(int(row[0]), tz=UTC)
                records.append(
                    MarketBar(
                        instrument_id=instrument.instrument_id,
                        provider_id=self.provider_id,
                        provider_symbol=mapping.provider_symbol,
                        session_date=bar_time.date(),
                        bar_time_utc=bar_time,
                        low=Decimal(str(row[1])),
                        high=Decimal(str(row[2])),
                        open=Decimal(str(row[3])),
                        close=Decimal(str(row[4])),
                        volume=Decimal(str(row[5])),
                        currency=instrument.quote_currency,
                        price_type=instrument.price_type or "spot",
                        observed_at=fetched_at,
                    )
                )
        except ProviderSchemaError as error:
            error.attach_raw(raw)
            raise
        except (ValueError, TypeError) as error:
            raise ProviderSchemaError(
                "Coinbase returned an invalid candle payload", raw_response=raw
            ) from error
        records.sort(key=lambda item: item.session_date)
        return MarketBarBatch(raw=raw, records=records)

    def fetch_incremental(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> MarketBarBatch:
        return self.fetch_history(mapping, instrument, start, end)
