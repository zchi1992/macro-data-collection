"""Rates and credit spreads, preserving each coordinate's own availability."""

from asset_data.metadata.datasets import DatasetView

RATES = {
    "us_treasury_par_yield_curve": DatasetView(
        "series_observations",
        "Par yield in percent.",
        ("curve_id", "tenor"),
        "rate",
        "government_yield",
        "yield_pct",
        "US",
    ),
    "us_overnight_rates": DatasetView(
        "series_observations",
        "Overnight rate in percent.",
        (),
        "rate",
        "reference_rate",
        "rate_pct",
        "US",
    ),
    "us_corporate_credit_spreads": DatasetView(
        "series_observations",
        "Option-adjusted spread in percentage points.",
        (),
        "credit",
        "option_adjusted_spread",
        "oas_pct",
        "US",
    ),
}
