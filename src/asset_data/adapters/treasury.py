"""PostgreSQL collector compatibility for Treasury."""

from datetime import date

from asset_data.domain import SeriesObservationBatch
from asset_data.process.parsers import treasury
from asset_data.providers.base import ProviderSchemaError
from asset_data.providers.treasury import TreasuryProvider, calendar_windows
from asset_data.registry.loader import InstrumentConfig, ProviderSymbolConfig


class TreasuryAdapter(TreasuryProvider):
    parser_version = treasury.PARSER_VERSION

    def fetch_history(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
        # Legacy storage uses one raw record for all requested calendar years.
        documents = [
            self.fetch_raw(mapping, first, last) for first, last in calendar_windows(start, end)
        ]
        if not documents:
            raise ValueError("An ordered Treasury date range is required")
        raw = documents[-1].model_copy(
            update={
                "content": b"\n".join(doc.content for doc in documents),
                "request_params": {
                    "years": list(range(start.year, end.year + 1)),
                    "provider_symbol": mapping.provider_symbol,
                },
                "observation_start": start,
                "content_type": "application/xml",
            }
        )
        try:
            batches = [
                treasury.parse(
                    doc.model_copy(update={"fetched_at": raw.fetched_at}), mapping, instrument
                )
                for doc in documents
            ]
        except ProviderSchemaError as error:
            error.attach_raw(raw)
            raise
        return SeriesObservationBatch(
            raw=raw,
            records=[r for batch in batches for r in batch.records],
            missing_periods=[d for batch in batches for d in batch.missing_periods],
        )

    def fetch_incremental(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
        return self.fetch_history(mapping, instrument, start, end)
