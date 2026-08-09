# Operations Runbook

## 初始化

```bash
docker compose up -d postgres
UV_PROJECT_ENVIRONMENT=venv uv sync --frozen
UV_PROJECT_ENVIRONMENT=venv uv run asset-data db upgrade
UV_PROJECT_ENVIRONMENT=venv uv run asset-data registry validate
UV_PROJECT_ENVIRONMENT=venv uv run asset-data registry sync
```

先执行来源健康检查，再做小范围回填：

```bash
UV_PROJECT_ENVIRONMENT=venv uv run asset-data sources verify --provider us_treasury --provider ny_fed
UV_PROJECT_ENVIRONMENT=venv uv run asset-data backfill --instrument RATE_US_TSY_10Y --start 2026-01-01
```

## 调度

将 `scripts/cron.example` 中的命令安装到目标主机；或者加载
`scripts/com.crossasset.collect.plist`。采集程序无常驻服务，所有状态保存在 PostgreSQL。

退出码：

| Code | 含义 |
|---:|---|
| 0 | 全部成功 |
| 10 | 部分成功 |
| 20 | 配置/凭据错误 |
| 30 | 阻断级质量错误 |
| 40 | 来源/网络错误 |
| 50 | 内部错误 |

## 排障与补跑

```bash
UV_PROJECT_ENVIRONMENT=venv uv run asset-data runs show --run-id <run-id>
UV_PROJECT_ENVIRONMENT=venv uv run asset-data quality check --run-id <run-id>
UV_PROJECT_ENVIRONMENT=venv uv run asset-data retry --run-id <run-id>
UV_PROJECT_ENVIRONMENT=venv uv run asset-data collect --instrument <canonical-id> --as-of YYYY-MM-DD
```

检查 `ops.ingestion_items` 的 `error_type/error_message`，再用 `raw.payloads.storage_uri`
定位原始响应。日志不得包含 API Key；运行环境应对 `.env` 和数据库密码使用主机凭据系统。

## 备份和恢复

每日使用自定义格式备份，并单独备份 raw volume：

```bash
pg_dump --format=custom --dbname="$ASSET_DATA_DATABASE_URL" --file=asset_data.dump
tar -czf raw-archive.tgz data/raw
```

恢复演练：

```bash
createdb asset_data_restore
pg_restore --clean --if-exists --dbname=asset_data_restore asset_data.dump
```

恢复后运行 `alembic current`、registry validate、视图计数和最近一条数据追溯检查。原始文件
和数据库 manifest 必须作为同一备份批次保留。

## 升级

依赖升级必须使用 `uv lock --upgrade-package <name>`，随后运行全部单元、合约和集成测试。
数据库升级先备份，再运行 `asset-data db upgrade`；不得直接修改生产 schema。
