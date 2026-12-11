# Architecture

## Source-backed dataset admission

1. Identify what one fact measures and which fields uniquely identify it across time.
2. Inspect representative source bytes, observation dates, publication information, units,
   revision markers and missing values. Record the evidence and usage-rights status in the source matrix.
3. Compare with an admitted contract, including quotation direction, time basis and return methodology.
4. Register a canonical instrument or map a compatible provider symbol. Record the approved
   contract ID and version separately from the provider's endpoint dataset name.
5. For a different grain or meaning, review the new contract and prove it with fixtures before
   publishing. Start from the example in `config/contracts/template.yaml`. Admitted definitions
   live at `config/contracts/<dataset_id>/v<version>.yaml`.

Provider adapters interpret the original response. `standardize_record` binds the parsed fact
to registered coordinates and `validate_record` checks the versioned field types, dimensions,
units and timestamps before publication. An incompatible input remains raw until its mapping or
contract is reviewed. A compatible nullable addition requires testing old files and readers.
A changed key, unit or time definition requires an explicit version or dataset decision.
A corrected value follows the existing contract and retains the prior data version.

The scalar contract stores a Treasury point as a separate series with explicit curve and tenor.
The market-bar contract covers UTC daily spot candles at the named venue. Select the contract by
record meaning and key. Business topic and polling frequency alone cannot identify a record family.

## 责任边界

```text
Official/licensed providers
        ↓
Provider adapters (HTTP, authentication, pagination, source schema)
        ↓
Immutable compressed payload + raw.payloads manifest
        ↓
Canonical Pydantic records + configured quality rules
        ↓
Versioned PostgreSQL canonical store
        ↓
read_api views → read-only Python client / SQL / optional DuckDB
```

平台只保存来源数据及其元数据，不计算研究特征。Provider symbols 只存在于
`metadata.provider_symbols` 和来源追踪字段；跨项目接口只接受 canonical ID。

## 一致性与失败模型

- HTTP 请求有 timeout、指数退避和有限重试；认证失败不重试。
- 每个原始响应以 UUID 命名并使用独占创建，已有文件永不覆盖。
- 归档完成后，在同一数据库事务中写入 payload manifest、canonical 版本和质量问题。
- 同一 provider/dataset/instrument 使用 PostgreSQL transaction advisory lock。
- 相同业务键且内容哈希相同不写新版本；内容改变时关闭旧版本并插入新版本。
- 单个 instrument 失败不会中止其他 instrument；run 结果为 `success`、`partial` 或
  `failed`。

## Vintage 语义

- `vintage_source=provider`：来源提供官方实时区间或 vintage date，例如 ALFRED。
- `vintage_source=ingestion_snapshot`：来源没有官方 vintage，只能回答平台实际抓取后
  的 point-in-time 状态。
- `vintage_source=none`：来源明确不支持且平台没有可靠快照语义。

Python Client 的 `vintage=` 同时检查 `available_at`。它不会把平台首次启动前的数据快照
伪装为当时可见的数据。

## 扩展边界

`LocalRawStore` 可替换为 S3-compatible RawStore，而无需改动 canonical schema。
当分钟级数据导致日增量达到百万行后，再根据性能证据评估 TimescaleDB/ClickHouse；
调度作业扩展到多流水线和多团队后再评估 Dagster/Prefect。

