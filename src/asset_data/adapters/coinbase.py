"""PostgreSQL collector compatibility for Coinbase."""

from datetime import date

from asset_data.domain import MarketBarBatch
from asset_data.process.parsers import coinbase
from asset_data.providers.coinbase import CoinbaseProvider
from asset_data.registry.loader import InstrumentConfig, ProviderSymbolConfig


class CoinbaseAdapter(CoinbaseProvider):
    parser_version = coinbase.PARSER_VERSION

    def fetch_history(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> MarketBarBatch:
        return coinbase.parse(self.fetch_raw(mapping, start, end), mapping, instrument)

    def fetch_incremental(
        self,
        mapping: ProviderSymbolConfig,
        instrument: InstrumentConfig,
        start: date,
        end: date,
    ) -> MarketBarBatch:
        return self.fetch_history(mapping, instrument, start, end)
