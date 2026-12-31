from __future__ import annotations

import json
from datetime import date, datetime
from decimal import InvalidOperation
from typing import Any, cast

from asset_data.domain import RawResponse, SeriesObservation, SeriesObservationBatch, VintageSource
from asset_data.metadata.references import InstrumentConfig, ProviderSymbolConfig
from asset_data.process.parsers.rates import RateFields
from asset_data.providers.base import ProviderSchemaError

PARSER_VERSION = "ny-fed-markets-json-v1"


def parse(
    raw: RawResponse,
    mapping: ProviderSymbolConfig,
    instrument: InstrumentConfig,
) -> SeriesObservationBatch:
    fetched_at = raw.fetched_at
    rate_type = mapping.transform_json.get("rate_type", "SOFR")
    fields = RateFields.resolve(mapping, date="effectiveDate", value="percentRate")
    try:
        raw_document: object = json.loads(raw.content)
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
            if row.get("type") == rate_type:
                if fields.value in row and row[fields.value] in (None, ""):
                    missing.append(date.fromisoformat(str(row.get(fields.date))))
                    continue
                records.append(_normalize_row(row, mapping, instrument, fetched_at, fields))
    except ProviderSchemaError as error:
        error.attach_raw(raw)
        raise
    except ValueError:
        raise ProviderSchemaError("NY Fed returned invalid JSON", raw_response=raw) from None
    records.sort(key=lambda item: item.observation_date)
    return SeriesObservationBatch(raw=raw, records=records, missing_periods=missing)


def _normalize_row(
    row: dict[str, Any],
    mapping: ProviderSymbolConfig,
    instrument: InstrumentConfig,
    fetched_at: datetime,
    fields: RateFields,
) -> SeriesObservation:
    try:
        observation_date = datetime.strptime(str(row[fields.date]), "%Y-%m-%d").date()
        value = fields.parse(row[fields.value])
    except (KeyError, ValueError, InvalidOperation):
        raise ProviderSchemaError("Invalid NY Fed reference-rate row") from None
    revision_raw = row.get("revisionIndicator")
    return SeriesObservation(
        instrument_id=instrument.instrument_id,
        provider_id=mapping.provider_id,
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
