from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

from asset_data.adapters.base import ProviderSchemaError
from asset_data.adapters.http import ResilientHttpClient
from asset_data.domain import RawResponse, SeriesObservation, SeriesObservationBatch, VintageSource
from asset_data.registry.loader import InstrumentConfig, ProviderSymbolConfig


class EcbAdapter:
    provider_id = "ecb"
    parser_version = "ecb-sdmx-csv-v1"
    base_url = "https://data-api.ecb.europa.eu/service/data"

    def __init__(self, *, client: ResilientHttpClient | None = None) -> None:
        self.client = client or ResilientHttpClient()

    def verify_credentials(self) -> None:
        return None

    def healthcheck(self) -> None:
        response = self.client.get(
            f"{self.base_url}/EXR/D.USD.EUR.SP00.A",
            params={"startPeriod": date.today().isoformat(), "format": "csvdata"},
        )
        if response.status_code != 200:
            raise ProviderSchemaError("ECB healthcheck failed")

    def fetch_history(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
        dataflow, key = mapping.provider_symbol.split("/", maxsplit=1)
        params: dict[str, str] = {
            "startPeriod": start.isoformat(),
            "endPeriod": end.isoformat(),
            "format": "csvdata",
        }
        response = self.client.get(f"{self.base_url}/{dataflow}/{key}", params=params)
        fetched_at = datetime.now(UTC)
        raw = RawResponse(
            provider_id=self.provider_id,
            dataset=mapping.dataset,
            request_params=params | {"dataflow": dataflow, "key": key},
            content=response.content,
            http_status=response.status_code,
            fetched_at=fetched_at,
            content_type=response.headers.get("content-type"),
            observation_start=start,
            observation_end=end,
        )
        try:
            text_content = response.content.decode("utf-8-sig")
            reader = csv.DictReader(io.StringIO(text_content))
            dimensions = ["FREQ", "CURRENCY", "CURRENCY_DENOM", "EXR_TYPE", "EXR_SUFFIX"]
            required = {"TIME_PERIOD", "OBS_VALUE", "KEY", *dimensions}
            if not reader.fieldnames or not required.issubset(reader.fieldnames):
                raise ProviderSchemaError("ECB CSV is missing required EXR dimensions or measures")
            records: list[SeriesObservation] = []
            missing: list[date] = []
            for row in reader:
                if row["KEY"] != f"{dataflow}.{key}" or [row[d] for d in dimensions] != key.split(
                    "."
                ):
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
                except (ValueError, InvalidOperation, KeyError) as error:
                    raise ProviderSchemaError(f"Invalid ECB observation: {row!r}") from error
                records.append(
                    SeriesObservation(
                        instrument_id=instrument.instrument_id,
                        provider_id=self.provider_id,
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
        except UnicodeDecodeError as error:
            raise ProviderSchemaError("ECB returned invalid UTF-8", raw_response=raw) from error
        return SeriesObservationBatch(raw=raw, records=records, missing_periods=missing)

    def fetch_incremental(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
        return self.fetch_history(mapping, instrument, start, end)
