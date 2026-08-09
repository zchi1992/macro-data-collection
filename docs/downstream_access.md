# Downstream Access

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

