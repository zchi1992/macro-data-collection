## Query parameters

Use `client.get_dataset(dataset_id, ...)` to read a pandas DataFrame.
For each business key, the client selects the eligible source with the lowest
priority number. The source tables above describe the mappings. Each measure
has its own unit in the field table.
Both datasets follow business calendars. Holidays can leave gaps.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `dataset_id` | string | Yes | Identifier from the US rates table. |
| `version` | integer | No | Check the legacy rates format (1 or 2). A mismatch raises an error. |
| `start` | date | No | First observation date, inclusive. |
| `end` | date | No | Last observation date, inclusive. |
| `vintage` | date | No | Use only revisions known by the end of this UTC day. Omit for the latest usable revision in the release. |

Use `describe_dataset(dataset_id)` to inspect the full `schema_hash` and the
eight-character `schema_id` of the selected release. Only the full hash
identifies the resolved schema for compatibility checks.

## Python example

Configure [read-only access](../downstream_access.md#read-a-private-dataset-release).
Record each dataset's release ID separately to reproduce both queries.

```python
from datetime import date

from asset_data.settings import Settings
from quant_data_client import QuantDataClient

settings = Settings()
client = QuantDataClient.from_settings(settings)
window = dict(start=date(2026, 7, 1), end=date(2026, 7, 31))
curve = client.get_dataset("us_treasury_par_yield_curve", version=2, **window)
funding = client.get_dataset("us_overnight_rates", version=2, **window)

print(curve[["observation_date", "tenor", "yield_pct"]])
print(funding[["observation_date", "instrument_id", "rate_pct"]])

for frame in (curve, funding):
    name = frame.attrs["dataset_id"]
    pinned = QuantDataClient.from_settings(settings, release_id=frame.attrs["release_id"])
    assert frame.equals(pinned.get_dataset(name, version=2, **window))
```

Sample output from synthetic Treasury and New York Fed test data follows.

```text
  observation_date tenor       yield_pct
0       2026-07-01   10Y  4.250000000000
  observation_date instrument_id        rate_pct
0       2026-07-01  RATE_US_SOFR  3.680000000000
```

See [source coverage](../source_matrix.md) for provider details.
Use `client.describe_dataset(dataset_id)` to inspect a release's pinned definition.
