"""PostgreSQL collector compatibility for NyFed."""

from datetime import date

from asset_data.domain import SeriesObservationBatch
from asset_data.process.parsers import ny_fed
from asset_data.providers.ny_fed import NyFedProvider
from asset_data.registry.loader import InstrumentConfig, ProviderSymbolConfig


class NyFedAdapter(NyFedProvider):
    parser_version = ny_fed.PARSER_VERSION

    def fetch_history(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
        return ny_fed.parse(self.fetch_raw(mapping, start, end), mapping, instrument)

    def fetch_incremental(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
        return self.fetch_history(mapping, instrument, start, end)
