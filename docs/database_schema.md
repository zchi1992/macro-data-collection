# Database Schema

## Versioned file contracts

The field and nullability definitions for published datasets are maintained once under
`config/contracts/`. A field can reference a shared definition in `fields.yaml`.
New release manifests embed the resolved fields and pin the source mappings.
See the [dataset dictionary](datasets/index.md) for query-time projections.
The schema below describes the legacy PostgreSQL source for migration.
A release manifest identifies the exact file contract version and partition layout.

Dataset views expose `provider` and `provider_code` for the source and its
instrument identifier. The v1 files and legacy history APIs keep `provider_id`
and `provider_symbol`. The legacy API's `provider` column holds the display name.

Physical v1 records retain `available_at` and `vintage_source` for historical
selection, plus `quality_status` and detailed flags for validation and replay.
Views expose only the warning rule IDs in `quality_flags`. For bars, the view
derives `observation_date` and `observation_time` from the UTC interval start.
Date-only series have no observation time. The optional `release_at` requires
an explicit source timestamp.

In `series_observations/v1` the logical key is instrument, provider and observation date.
The Treasury mapping writes both `curve_id` and `tenor`; missing tenors have no row.
In `market_bars/v1` the key is instrument, provider, venue, interval and UTC start.
Each product has one approved spot-price basis. An additional adjustment methodology needs its
own admission and key decision.

Dates denote source observation or session dates. Timestamps are UTC. Decimal measures have
precision 38 and scale 12 in Parquet. For snapshot-only data, the earliest observed availability
of a version is its first capture. Official ALFRED vintages have a date, represented at UTC
midnight for daily cutoff queries; exact intraday publication time is unknown. Repeated identical
content preserves its first availability. A correction appends a version. Source and quality
metadata remain available alongside the measures.

## Schemas

| Schema | 内容 |
|---|---|
| `metadata` | providers、canonical instruments、provider mappings |
| `raw` | 不可变文件的 manifest、请求参数和校验值 |
| `canonical` | 市场 bar 与通用时间序列的版本化记录 |
| `ops` | run、item、checkpoint、错误和质量问题 |
| `read_api` | 下游稳定读取视图 |

初始迁移为 `0001`。迁移兼容 PostgreSQL 16–18，Docker 默认使用 PostgreSQL 18。

## 业务键和版本

市场业务键：

```text
instrument_id, provider_id, interval, session_date, price_type, adjustment_type
```

通用序列业务键：

```text
instrument_id, provider_id, observation_date
```

当前版本由 partial unique index 强制唯一。每次内容变化增加 `version_no`，并使用
`valid_from`/`valid_to` 记录平台系统时间。`record_hash` 排除质量状态和抓取时间，避免
无意义版本膨胀。

## Read API

- `v_market_daily`
- `v_latest_market`
- `v_series_history`
- `v_series_versions`
- `v_latest_series`
- `v_data_freshness`
- `v_instruments`

默认视图排除 `quarantined/missing/unavailable`，先按 provider priority，再按质量和
抓取时间排名，不前向填充。

## 权限

迁移创建 NOLOGIN 组角色 `asset_data_reader` 并只授权 `read_api`。生产环境创建独立
登录用户并将其授予该组角色，写入账户不得交给下游项目。

