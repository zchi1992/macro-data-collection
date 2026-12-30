# Dataset dictionary

## Interest rates

### United States

| Dataset | Dataset ID | Coverage | Update frequency |
|---|---|---|---|
| [Treasury par yield curve](#treasury-par-yield-curve) | `us_treasury_par_yield_curve` | 3M, 2Y, 5Y, 10Y, 30Y | Daily on Treasury business days |
| [Overnight funding rates](#overnight-funding-rates) | `us_overnight_rates` | SOFR | Daily on New York Fed publication days |

Both datasets return a pandas DataFrame. See [query parameters](#query-parameters),
[shared output fields](#shared-output-fields) and the [Python example](#python-example).
The first edition covers US rates. Use `client.list_datasets()` to discover all
views in a published release.

#### Treasury par yield curve

Use `us_treasury_par_yield_curve` to compare US Treasury par yields across maturities
on the same observation date. The collector reads the US Treasury daily curve.
A missing maturity has no row. Do not treat it as a zero yield.

| Output field | Type | Description |
|---|---|---|
| `curve_id` | string | `US_TREASURY_PAR` for the nominal par yield curve. |
| `tenor` | string | Time to maturity. M denotes months and Y denotes years. |
| `yield_pct` | decimal | Par yield in percent. A value of `4.25` means 4.25%. |

The FRED column lists daily constant maturity series for comparison. The
`provider_code` returned by the current Treasury feed uses the Treasury column.

| Tenor | US Treasury (`us_treasury`) | FRED reference |
|---|---|---|
| 3M | `BC_3MONTH` | `DGS3MO` |
| 2Y | `BC_2YEAR` | `DGS2` |
| 5Y | `BC_5YEAR` | `DGS5` |
| 10Y | `BC_10YEAR` | `DGS10` |
| 30Y | `BC_30YEAR` | `DGS30` |

#### Overnight funding rates

Use `us_overnight_rates` to track the Secured Overnight Financing Rate (SOFR).
The New York Fed typically publishes SOFR around 08:00 Eastern time for the
previous business day. Filter by `observation_date` for the effective date.

| Output field | Type | Description |
|---|---|---|
| `rate_pct` | decimal | Annualized SOFR in percent. A value of `3.68` means 3.68%. |

| Series | Instrument ID | Primary provider and code | Backup provider and code |
|---|---|---|---|
| SOFR | `RATE_US_SOFR` | `ny_fed` / `525` | `fred` / `SOFR` |

## Query parameters

Call `client.get_dataset(dataset_id, start=..., end=..., vintage=...)`.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `dataset_id` | string | Yes | Dataset ID from the [US rates table](#united-states). |
| `start` | date | No | First observation date, inclusive. |
| `end` | date | No | Last observation date, inclusive. |
| `vintage` | date | No | Return only versions known by the end of this UTC day. Omit for the latest usable revision in the selected release. |

## Shared output fields

| Field | Type | Description |
|---|---|---|
| `instrument_id` | string | Stable series identifier, such as `RATE_US_TSY_10Y` or `RATE_US_SOFR`. |
| `observation_date` | date | Treasury curve date or SOFR effective date. |
| `observation_time` | time | UTC observation time. Null for date-only observations. |
| `unit` | string | `percent` for both datasets. |
| `provider` | string | Source of the selected observation. |
| `provider_code` | string | Identifier used by that provider. |
| `release_at` | timestamp | Actual publication time in UTC, null when absent. A schedule or an ALFRED vintage date alone cannot establish this time. |
| `ingested_at` | timestamp | UTC time the platform first captured this version. |
| `quality_flags` | list[string] | Distinct warning rule IDs. An empty list means no warnings were recorded. |

## Python example

Configure [read-only access](../downstream_access.md#read-a-private-dataset-release).
Read both datasets from the same release by pinning the second query to the
release ID returned by the first. Both currently share the same source snapshot.

```python
from datetime import date

from asset_data.settings import Settings
from quant_data_client import QuantDataClient

settings = Settings()
client = QuantDataClient.from_settings(settings)
window = dict(start=date(2026, 7, 1), end=date(2026, 7, 31))
curve = client.get_dataset("us_treasury_par_yield_curve", **window)
pinned = QuantDataClient.from_settings(settings, release_id=curve.attrs["release_id"])
funding = pinned.get_dataset("us_overnight_rates", **window)

print(curve[["observation_date", "tenor", "yield_pct"]])
print(funding[["observation_date", "instrument_id", "rate_pct"]])
```

Sample output from the repository's synthetic test data follows.

```text
  observation_date tenor       yield_pct
0       2026-07-01   10Y  4.250000000000
  observation_date instrument_id        rate_pct
0       2026-07-01  RATE_US_SOFR  3.680000000000
```

Use `pinned.describe_dataset(dataset_id)` to inspect the full field list.
Save the dataset ID, query parameters, client version and the DataFrame's
`source_dataset_id`, `contract_version` and `release_id` to reproduce a query.
See [source coverage](../source_matrix.md) for provider details.
