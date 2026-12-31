from __future__ import annotations

import json
from datetime import UTC, date, datetime, time
from decimal import InvalidOperation
from typing import Any, cast

from asset_data.domain import (
    RawResponse,
    SeriesObservation,
    SeriesObservationBatch,
    VintageSource,
)
from asset_data.metadata.references import InstrumentConfig, ProviderSymbolConfig
from asset_data.process.parsers.rates import RateFields
from asset_data.providers.base import ProviderSchemaError

PARSER_VERSION = "fred-json-v1"


def parse(
    raw: RawResponse,
    mapping: ProviderSymbolConfig,
    instrument: InstrumentConfig,
) -> SeriesObservationBatch:
    fetched_at = raw.fetched_at
    fields = RateFields.resolve(mapping, date="date", value="value")
    try:
        raw_document: object = json.loads(raw.content)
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
            parsed = _normalize_item(
                item,
                mapping,
                instrument,
                fetched_at,
                fields,
                official_vintages="output_type" in raw.request_params,
            )
            if parsed is not None:
                records.append(parsed)
            else:
                missing.add(date.fromisoformat(str(item.get(fields.date))))
    except ProviderSchemaError as error:
        error.attach_raw(raw)
        raise
    except ValueError:
        raise ProviderSchemaError("FRED returned invalid JSON", raw_response=raw) from None
    records.sort(
        key=lambda record: (
            record.observation_date,
            record.provider_vintage_date or date.min,
        )
    )
    return SeriesObservationBatch(raw=raw, records=records, missing_periods=sorted(missing))


def _normalize_item(
    item: dict[str, Any],
    mapping: ProviderSymbolConfig,
    instrument: InstrumentConfig,
    fetched_at: datetime,
    fields: RateFields,
    *,
    official_vintages: bool,
) -> SeriesObservation | None:
    if fields.value not in item or fields.date not in item:
        raise ProviderSchemaError("Missing mapped FRED observation field")
    raw_value = item[fields.value]
    if raw_value in (None, "."):
        return None
    try:
        value = fields.parse(raw_value)
        observation_date = date.fromisoformat(str(item[fields.date]))
    except (InvalidOperation, KeyError, ValueError):
        raise ProviderSchemaError("Invalid FRED observation") from None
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
        provider_id=mapping.provider_id,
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
