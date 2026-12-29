"""Price, exchange rate and interval market observations."""

from asset_data.metadata.datasets import DatasetView

MARKETS = {
    "fx_reference_rates": DatasetView(
        "series_observations",
        "One reference exchange rate per currency pair and observation date.",
        "Quote currency per base currency, preserving the source quotation direction.",
        ("observation_date",),
        "fx",
        "spot",
        "exchange_rate",
    ),
    "commodity_spot_prices": DatasetView(
        "series_observations",
        "One spot assessment per commodity series and observation date.",
        "Spot price in the unit stated on the observation.",
        ("observation_date",),
        "commodity",
        "commodity",
        "spot_price",
    ),
    "equity_index_levels": DatasetView(
        "series_observations",
        "One closing level per equity index and observation date.",
        "Published price index in index points.",
        ("observation_date", "price_basis"),
        "equity",
        "index",
        "index_level",
    ),
    "daily_spot_bars": DatasetView(
        "market_bars",
        "One closed daily UTC interval per spot product and venue.",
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
