# Database Schema

## Versioned file contracts

The [rates file](../config/datasets/rates.yaml) groups independent datasets
under `us`. Each dataset ID is a mapping key. References to
[shared fields](../config/fields.yaml) expand
before validation. Public columns, keys and units appear in the
[generated dictionary](datasets/index.md). The Treasury key is observation
date and tenor. SOFR uses observation date and instrument ID. Storage also
distinguishes providers, official vintages and capture times.

`business_key` identifies one observation across sources and revisions.
The reader accepts the former spelling `primary_key` in pinned definitions.
New manifests and `describe_dataset()` use `business_key`. Upgrade readers
before writing new releases. The key fields and Parquet columns are unchanged.

The [source mappings](../config/mappings/rates.yaml) specify how to read each
feed. The release pins its resolved mappings, including input columns, input
units and source priorities. Changes to these rules affect new captures.
Replay uses the archived rules. Earlier captures that predate explicit field
mappings retain the parser's original column names and percent units.

Dataset and mapping YAML use the dataset ID alone. Remove `version` from local
copies of those files when upgrading. Leave archived manifests intact.
Python computes the [schema hash](architecture.md#architecture-invariants)
after expanding field references and defaults. The two legacy daily calendar
labels resolve to `daily` for hashing. The manifest stores `contract_snapshot`
and the full `schema_hash`. New Parquet footers carry the same hash.

The first eight hex digits form the `schema_id`. Before writing files under
`standard/<dataset_id>/schema=<schema_id>/`, the writer reserves the ID
with an immutable full hash at `catalog/<dataset_id>/schemas/<schema_id>.sha256`.
A collision blocks the write. Old `schema=v1/` and `schema=v2/` keys remain valid.
The numeric `contract_version` and pointer `schema_version` retain the legacy
rates format for compatibility. Check the full hash for schema equality.
Daily updates and corrections create new releases. For incompatible changes,
validate and rebuild history under a fresh prefix before switching readers.
Earlier releases remain readable at their original prefix with their pinned
definition. Generic pre-refactor staging files require their original reader.

Both rates datasets use v2. The dataset ID identifies the curve and each
measure declares its own unit in the definition and dictionary. Files group
observations by source mapping within each date partition. The Parquet footer
records the provider and code once per file. These values are covered by the
file digest. The reader uses the pinned mapping priorities to return one
eligible observation per business key. Earlier v1 releases retain their
original columns when read by ID.

The public field `quality_flags` contains distinct warning IDs. Detailed findings stay
in run reports. A historical warning without rule IDs uses `legacy_warning`.
Two internal columns preserve revision evidence, `provider_vintage_date` and
`revision_number`. A verified ALFRED vintage establishes daily availability.
Other versions first become visible on capture. A correction to the same
official vintage also becomes visible on capture. Only a provider timestamp
can populate `release_at`. Decimal rates have precision 38 and scale 12.

The following schemas belong to the legacy PostgreSQL service.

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

