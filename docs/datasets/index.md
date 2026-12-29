# Dataset dictionary

Use `QuantDataClient.list_datasets()` to find views backed by a published release.
A view can return zero rows when none of its series have data in that release or
date range. Use `describe_dataset(name)` for the grain, columns, types, units and
time conventions, then `get_dataset(name, ...)` to read a pandas DataFrame.

## Choose a view

| View | One row after source selection | Measures and dimensions |
|---|---|---|
| `us_treasury_par_yield_curve` | One curve point per observation date, curve and maturity | `curve_id`, `tenor`, `yield_pct` in percent. Absent tenors have no row. |
| `us_overnight_rates` | One rate per series and effective date | `rate_pct` in percent. The current feed covers SOFR. |
| `us_corporate_credit_spreads` | One spread per corporate bond index and date | `oas_pct` in percentage points. IG and HY are separate series. |
| `fx_reference_rates` | One rate per currency pair and date | `exchange_rate` in the source direction. `USD_per_EUR` means dollars for one euro. |
| `commodity_spot_prices` | One spot assessment per commodity series and date | `spot_price` per the stated `unit`, such as USD per barrel. |
| `equity_index_levels` | One closing level per index and date | `index_level` in points and `price_basis` for the index methodology. |
| `daily_spot_bars` | One closed UTC day per product and venue | `session_date`, `bar_time_utc` (start), `venue`, `interval`, `price_type`, `open`, `high`, `low`, `close` in quote `currency` per base unit and `volume` in base units. |

The first six views use `observation_date` and `unit` from `series_observations`.
The bar view uses `market_bars`. Each view inherits the release ID of its source.
See [source coverage](../source_matrix.md) for available feeds and
[file contracts](../database_schema.md#versioned-file-contracts) for storage keys.

## Shared fields

All views identify the series or product with `instrument_id`. The `provider`
column identifies the source, and `provider_code` is the identifier that source
uses for the instrument. For example, SOFR is `525` at `ny_fed` and `SOFR` at `fred`.

| Field | Meaning |
|---|---|
| `observation_date` | Date the value describes. Use this field to filter or group observations, including when publication time is unknown. |
| `observation_time` | UTC time of day when the source supplies one. Date-only observations have a null time. Daily Coinbase candles use the start of the UTC interval. |
| `release_at` | Actual provider publication timestamp in UTC, null when absent. A scheduled release, a vintage date and a capture time cannot establish this timestamp. |
| `ingested_at` | UTC time the platform captured this version. |
| `quality_flags` | List of distinct warning rule IDs, such as `["rate_range"]`. An empty list means no flags were recorded. The [run report](../operations.md#investigate-a-capture-without-publishing) retains the findings. |

## Reproduce a query

Use the [read-only settings](../downstream_access.md#read-a-private-dataset-release)
for the selected bucket. This example reads July FX observations as known by the
end of August 1 UTC, then repeats the query against the same release.

```python
from datetime import date

from asset_data.settings import Settings
from quant_data_client import QuantDataClient

client = QuantDataClient.from_settings(Settings())
name = "fx_reference_rates"
window = dict(start=date(2026, 7, 1), end=date(2026, 7, 31), vintage=date(2026, 8, 1))
rates = client.get_dataset(name, **window)
pinned = QuantDataClient.from_settings(Settings(), release_id=rates.attrs["release_id"])
print(pinned.describe_dataset(name))
assert rates.equals(pinned.get_dataset(name, **window))
```

Save the view name, query parameters, client version and the frame's
`source_dataset_id`, `contract_version` and `release_id` attributes. Date bounds
are inclusive. Omit `vintage` for the latest usable revision within the selected
release. A historical cutoff also checks what was knowable by the end of that UTC
day. For example, an ALFRED vintage date can establish daily availability while
`release_at` stays null. A snapshot without a verified vintage becomes visible
at its first capture.
