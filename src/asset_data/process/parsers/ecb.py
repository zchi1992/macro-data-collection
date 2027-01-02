from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal, InvalidOperation

from asset_data.domain import RawResponse, SeriesObservation, SeriesObservationBatch, VintageSource
from asset_data.metadata.references import InstrumentConfig, ProviderSymbolConfig
from asset_data.providers.base import ProviderSchemaError

PARSER_VERSION = "ecb-sdmx-csv-v1"


def parse(
    raw: RawResponse,
    mapping: ProviderSymbolConfig,
    instrument: InstrumentConfig,
) -> SeriesObservationBatch:
    fetched_at = raw.fetched_at
    dataflow, key = mapping.provider_symbol.split("/", maxsplit=1)
    try:
        text_content = raw.content.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text_content))
        dimensions = ["FREQ", "CURRENCY", "CURRENCY_DENOM", "EXR_TYPE", "EXR_SUFFIX"]
        required = {"TIME_PERIOD", "OBS_VALUE", "KEY", *dimensions}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ProviderSchemaError("ECB CSV is missing required EXR dimensions or measures")
        records: list[SeriesObservation] = []
        missing: list[date] = []
        for row in reader:
            if row["KEY"] != f"{dataflow}.{key}" or [row[d] for d in dimensions] != key.split("."):
                raise ProviderSchemaError("ECB series key or dimensions differ from mapping")
            quote, base = row["CURRENCY"], row["CURRENCY_DENOM"]
            if (quote, base) != (instrument.quote_currency, instrument.base_currency):
                raise ProviderSchemaError("ECB quotation direction differs from instrument")
            source_unit = row.get("UNIT")
            if source_unit and source_unit not in (quote, f"{quote} per {base}"):
                raise ProviderSchemaError("ECB source unit conflicts with quotation dimensions")
            try:
                observation_date = date.fromisoformat(row["TIME_PERIOD"])
                if not row["OBS_VALUE"]:
                    missing.append(observation_date)
                    continue
                value = Decimal(row["OBS_VALUE"])
            except (ValueError, InvalidOperation, KeyError, TypeError):
                raise ProviderSchemaError("Invalid ECB observation") from None
            records.append(
                SeriesObservation(
                    instrument_id=instrument.instrument_id,
                    provider_id=mapping.provider_id,
                    provider_symbol=mapping.provider_symbol,
                    observation_date=observation_date,
                    value=value,
                    unit=f"{quote}_per_{base}",
                    frequency=instrument.frequency,
                    available_at=fetched_at,
                    vintage_source=VintageSource.INGESTION_SNAPSHOT,
                    observed_at=fetched_at,
                )
            )
    except ProviderSchemaError as error:
        error.attach_raw(raw)
        raise
    except UnicodeDecodeError:
        raise ProviderSchemaError("ECB returned invalid UTF-8", raw_response=raw) from None
    return SeriesObservationBatch(raw=raw, records=records, missing_periods=missing)
