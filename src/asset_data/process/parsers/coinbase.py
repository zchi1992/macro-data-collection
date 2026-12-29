from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from asset_data.domain import MarketBar, MarketBarBatch, RawResponse
from asset_data.metadata.references import InstrumentConfig, ProviderSymbolConfig
from asset_data.providers.base import ProviderSchemaError

PARSER_VERSION = "coinbase-candles-v1"


def parse(
    raw: RawResponse,
    mapping: ProviderSymbolConfig,
    instrument: InstrumentConfig,
) -> MarketBarBatch:
    fetched_at = raw.fetched_at
    try:
        raw_document: object = json.loads(raw.content)
        if not isinstance(raw_document, list):
            raise ProviderSchemaError("Coinbase candles response must be a list")
        document = cast(list[object], raw_document)
        records: list[MarketBar] = []
        for unknown_row in document:
            if not isinstance(unknown_row, list):
                raise ProviderSchemaError("Unexpected Coinbase candle")
            row_objects = cast(list[object], unknown_row)
            if len(row_objects) < 6:
                raise ProviderSchemaError("Unexpected Coinbase candle")
            row = cast(list[Any], row_objects)
            bar_time = datetime.fromtimestamp(int(row[0]), tz=UTC)
            records.append(
                MarketBar(
                    instrument_id=instrument.instrument_id,
                    provider_id=mapping.provider_id,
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
    except (ValueError, TypeError, InvalidOperation, OSError, OverflowError):
        raise ProviderSchemaError(
            "Coinbase returned an invalid candle payload", raw_response=raw
        ) from None
    records.sort(key=lambda item: item.session_date)
    return MarketBarBatch(raw=raw, records=records)
