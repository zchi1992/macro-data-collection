"""Price, exchange rate and interval market observations."""

from asset_data.metadata.datasets import DatasetView

MARKETS = {
    "fx_reference_rates": DatasetView(
        "series_observations",
        "Quote currency per base currency, preserving the source quotation direction.",
        (),
        "fx",
        "spot",
        "exchange_rate",
    ),
    "commodity_spot_prices": DatasetView(
        "series_observations",
        "Spot price in the unit stated on the observation.",
        (),
        "commodity",
        "commodity",
        "spot_price",
    ),
    "equity_index_levels": DatasetView(
        "series_observations",
        "Published price index in index points.",
        ("price_basis",),
        "equity",
        "index",
        "index_level",
    ),
    "daily_spot_bars": DatasetView(
        "market_bars",
        "OHLC in quote currency per base unit. Volume in base units.",
        (
            "session_date",
            "bar_time_utc",
            "venue",
            "interval",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "currency",
            "price_type",
        ),
        "crypto",
        "spot",
    ),
}
