from __future__ import annotations

from datetime import date, datetime
from decimal import InvalidOperation
from xml.etree import ElementTree

from asset_data.domain import RawResponse, SeriesObservation, SeriesObservationBatch, VintageSource
from asset_data.metadata.references import InstrumentConfig, ProviderSymbolConfig
from asset_data.process.parsers.rates import RateFields
from asset_data.providers.base import ProviderSchemaError

PARSER_VERSION = "treasury-atom-v1"


def parse(
    raw: RawResponse,
    mapping: ProviderSymbolConfig,
    instrument: InstrumentConfig,
) -> SeriesObservationBatch:
    fetched_at = raw.fetched_at
    if raw.observation_start is None or raw.observation_end is None:
        raise ProviderSchemaError("Treasury request window is missing", raw_response=raw)
    start, end = raw.observation_start, raw.observation_end
    missing: list[date] = []
    try:
        records = _parse_document(
            raw.content,
            mapping=mapping,
            instrument=instrument,
            start=start,
            end=end,
            fetched_at=fetched_at,
            missing=missing,
        )
    except ProviderSchemaError as error:
        error.attach_raw(raw)
        raise
    records.sort(key=lambda item: item.observation_date)
    return SeriesObservationBatch(raw=raw, records=records, missing_periods=missing)


def _parse_document(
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
    except ElementTree.ParseError:
        raise ProviderSchemaError("Invalid Treasury XML") from None
    records: list[SeriesObservation] = []
    columns = RateFields.resolve(mapping, date="NEW_DATE", value=mapping.provider_symbol)
    for properties in root.findall(".//{*}properties"):
        fields = {child.tag.rsplit("}", 1)[-1]: child.text for child in properties}
        date_raw = fields.get(columns.date)
        if not date_raw and columns.date == "NEW_DATE":
            date_raw = fields.get("Date")
        value_raw = fields.get(columns.value)
        if not date_raw:
            raise ProviderSchemaError("Missing mapped Treasury observation date")
        try:
            observation_date = datetime.fromisoformat(date_raw.replace("Z", "+00:00")).date()
            if not start <= observation_date <= end:
                continue
            if value_raw in (None, ""):
                missing.append(observation_date)
                continue
            value = columns.parse(value_raw)
        except (ValueError, InvalidOperation):
            raise ProviderSchemaError("Invalid Treasury row") from None
        records.append(
            SeriesObservation(
                instrument_id=instrument.instrument_id,
                provider_id=mapping.provider_id,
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
