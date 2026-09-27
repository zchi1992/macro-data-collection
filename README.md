# Cross-Asset Data Collection Platform

面向 Dashboard、Notebook、回测和研究 Agent 的跨资产日频数据底座。平台按 canonical
ID 采集、归档、校验和版本化保存市场、利率、信用、外汇、商品与加密货币数据；不计算收益率、
波动率、因子或交易信号。

## 当前覆盖

- 注册表包含 58 个 Tier 1 canonical instruments。
- 已实现官方 Adapter：U.S. Treasury、New York Fed、FRED/ALFRED、ECB、Coinbase。
- 已核验且存在 mapping 的序列可直接采集；需要 FRED API Key 的序列会明确返回配置错误。
- 尚无稳定免费授权来源的指数、连续期货和非美国国债保留为 `pending`，不会使用代理序列冒充。

完整状态见 [来源矩阵](docs/source_matrix.md)。

## 快速启动

要求：Python 3.13、uv、Docker Compose。

```bash
cp .env.example .env
docker compose up -d postgres
UV_PROJECT_ENVIRONMENT=venv uv sync --frozen
UV_PROJECT_ENVIRONMENT=venv uv run asset-data db upgrade
UV_PROJECT_ENVIRONMENT=venv uv run asset-data registry sync
UV_PROJECT_ENVIRONMENT=venv uv run asset-data sources verify --provider us_treasury --provider ny_fed
```

FRED/ALFRED 需要从 FRED 申请 API Key，并设置 `ASSET_DATA_FRED_API_KEY`。

回填与每日采集：

```bash
UV_PROJECT_ENVIRONMENT=venv uv run asset-data backfill --instrument RATE_US_TSY_10Y --start 2021-01-01
UV_PROJECT_ENVIRONMENT=venv uv run asset-data backfill --instrument CRYPTO_BTCUSD --start 2025-01-01
UV_PROJECT_ENVIRONMENT=venv uv run asset-data collect --group tier1 --as-of 2026-07-30
UV_PROJECT_ENVIRONMENT=venv uv run asset-data collect-due
UV_PROJECT_ENVIRONMENT=venv uv run asset-data retry --run-id <run-id>
UV_PROJECT_ENVIRONMENT=venv uv run asset-data quality check --run-id <run-id>
UV_PROJECT_ENVIRONMENT=venv uv run asset-data runs show --run-id <run-id>
```

`collect-due` 由 cron/launchd 每 30 分钟调用，自行判断 NYSE 收盘加 60 分钟窗口和
UTC 加密货币日界线。重复调用由业务唯一键、内容哈希和 advisory lock 保证幂等。

## 开发检查

```bash
uv lock --check
UV_PROJECT_ENVIRONMENT=venv uv run ruff check .
UV_PROJECT_ENVIRONMENT=venv uv run pyright
UV_PROJECT_ENVIRONMENT=venv uv run pytest -m "not integration"
UV_PROJECT_ENVIRONMENT=venv uv run pytest -m integration
```

集成测试使用 Testcontainers，需要可用的 Docker daemon。
这里显式使用非隐藏的 `venv/`，避免部分 macOS 环境跳过隐藏 `.pth` 文件；Linux CI 仍可使用
uv 默认的 `.venv`。

## 数据读取

```python
from datetime import date
from asset_data_client import AssetDataClient

client = AssetDataClient("postgresql+psycopg://research_reader:password@localhost:55432/asset_data")
history = client.get_series_history(
    ["RATE_US_TSY_10Y"],
    date(2025, 1, 1),
    date(2026, 7, 30),
)
```

下游账户只应继承数据库组角色 `asset_data_reader`。详见
[下游访问](docs/downstream_access.md)。

## 文档

- [架构](docs/architecture.md)
- [数据库](docs/database_schema.md)
- [来源矩阵](docs/source_matrix.md)
- [运维手册](docs/operations.md)
- [下游访问](docs/downstream_access.md)
