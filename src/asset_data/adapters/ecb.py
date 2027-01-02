"""PostgreSQL collector compatibility for Ecb."""

from datetime import date

from asset_data.domain import SeriesObservationBatch
from asset_data.process.parsers import ecb
from asset_data.providers.ecb import EcbProvider
from asset_data.registry.loader import InstrumentConfig, ProviderSymbolConfig


class EcbAdapter(EcbProvider):
    parser_version = ecb.PARSER_VERSION

    def fetch_history(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
        return ecb.parse(self.fetch_raw(mapping, start, end), mapping, instrument)

    def fetch_incremental(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> SeriesObservationBatch:
        return self.fetch_history(mapping, instrument, start, end)
