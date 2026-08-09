# Database Schema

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

