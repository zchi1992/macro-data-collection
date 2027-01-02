# Downstream Access

## Read a private dataset release

Start with the [dataset dictionary](datasets/index.md) for datasets, units
and examples. The example below pins a SOFR release.

Use a bucket-scoped read-only R2 token with the four `ASSET_DATA_R2_*` settings
from `.env.example`. The Python reader downloads the selected manifest and the
Parquet files whose date bounds overlap the request. Save the dataset ID and
release ID with the research result so subsequent reads use the same files.

```python
from datetime import date

from asset_data.settings import Settings
from asset_data.release.catalog import ReleaseReader
from asset_data.storage.object_store import S3ObjectStore
from quant_data_client import QuantDataClient

# For a rehearsal, use the exact prefix supplied to the migration command.
store = S3ObjectStore.from_settings(Settings(), prefix="staging/rehearsal-01")
release = ReleaseReader(store).resolve("us_overnight_rates")
client = QuantDataClient(store, release_id=release.release_id)
frame = client.get_dataset(
    release.dataset_id, version=2, start=date(2026, 6, 1), end=date(2026, 6, 30),
    vintage=date(2026, 7, 10),
)
print(release.dataset_id, release.release_id, frame)
```

For a bucket-root deployment, use `QuantDataClient.from_settings(Settings())`
to follow latest, or supply `release_id=` to repeat a particular release.
Pin the Treasury curve independently. A vintage date asks what
was knowable by the end of that UTC day within the pinned dataset. Official
vintages carry their source date and availability time. Platform snapshots
first become visible at ingestion. For each key, the reader applies the release's source
priorities to eligible observations. In v2, inspect each measure's unit with
`describe_dataset` and use the dictionary for provider codes. A missing value or empty
period stays missing. A pinned client's `get_freshness()` evaluates age at release
creation. A client following latest evaluates age at query time.

The optional `version` argument checks the legacy rates format. Use
`describe_dataset(dataset_id)["schema_hash"]` to compare resolved schemas.
The returned `name` comes from the [reader notes](datasets/descriptions.yaml)
bundled with the client, falling back to the dataset ID. Older releases keep
their pinned name. Upgrade readers before publishing snapshots without `name`.
Choose the release with `release_id` when constructing the client. A mismatch
raises an error. A release must include a definition and pinned source mappings.
Keep older generic staging prefixes paired with their previous client version.

The series history compatibility methods expose SQL-style aliases for admitted
rates. PostgreSQL UUIDs and all out-of-scope records remain in the archived
`legacy/` tables. The legacy database client still serves market queries.

The compatibility import `asset_data_client.AssetDataClient` supports existing
database-URL clients during the transition. The following PostgreSQL procedures
apply to the legacy deployment and to reconciliations of a restored backup.

## 创建登录账户

迁移只创建 NOLOGIN 组角色。管理员使用 psql 变量执行：

```bash
psql "$ASSET_DATA_DATABASE_URL" \
  --set=reader_user=research_reader \
  --set=reader_password='<secret>' \
  --file=scripts/create_reader.sql
```

该账户只能 `USAGE read_api` 和 `SELECT` 其中的视图。

## Python

```python
from datetime import date
from asset_data_client import AssetDataClient

client = AssetDataClient(READER_DATABASE_URL)
latest = client.get_latest_market(["CRYPTO_BTCUSD"])
history = client.get_series_history(
    ["RATE_US_TSY_10Y"],
    date(2020, 1, 1),
    date.today(),
)
as_known = client.get_series_history(
    ["CREDIT_US_IG_OAS"],
    date(2020, 1, 1),
    date(2020, 12, 31),
    vintage=date(2021, 1, 15),
)
```

## DuckDB（可选）

研究人员可使用 DuckDB PostgreSQL extension，以只读 DSN attach `read_api`；它不是采集
依赖或事实库。大量离线研究需要 Parquet 时，从稳定视图导出带日期的只读快照，不直接读取
`canonical` 或 `raw`。

## 数据解释

- `session_date` 是来源市场的交易日；`bar_time_utc` 是 UTC 时间戳。
- `observation_date`、`release_at`、`available_at`、`ingested_at` 含义不同。
- `stale` 不代表零变化；视图不会前向填充。
- 每行保留 provider 和 quality status；跨源拼接时下游可检测 provider 变化。

