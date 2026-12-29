"""Rates and credit spreads, preserving each coordinate's own availability."""

from asset_data.metadata.datasets import DatasetView

RATES = {
    "us_treasury_par_yield_curve": DatasetView(
        "series_observations",
        "One US Treasury par yield per observation date, curve and tenor.",
        "Par yield in percent.",
        ("observation_date", "curve_id", "tenor"),
        "rate",
        "government_yield",
        "yield_pct",
        "US",
    ),
    "us_overnight_rates": DatasetView(
        "series_observations",
        "One US overnight reference rate per effective date and series.",
        "Overnight rate in percent.",
        ("observation_date",),
        "rate",
        "reference_rate",
        "rate_pct",
        "US",
    ),
    "us_corporate_credit_spreads": DatasetView(
        "series_observations",
        "One option-adjusted spread per observation date and US corporate bond index.",
        "Option-adjusted spread in percentage points.",
        ("observation_date",),
        "credit",
        "option_adjusted_spread",
        "oas_pct",
        "US",
    ),
}
