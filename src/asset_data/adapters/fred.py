"""PostgreSQL collector compatibility for Fred."""

from datetime import date

from asset_data.domain import SeriesObservationBatch
from asset_data.process.parsers import fred
from asset_data.providers.fred import FredProvider
from asset_data.registry.loader import InstrumentConfig, ProviderSymbolConfig


class FredAdapter(FredProvider):
    parser_version = fred.PARSER_VERSION

    def fetch_history(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
        return fred.parse(self.fetch_raw(mapping, start, end), mapping, instrument)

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
