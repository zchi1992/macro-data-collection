# Architecture

## System Overview

Quantitative research projects often rely on overlapping datasets from multiple
providers. Acquiring, cleaning, standardizing and integrating these datasets
independently duplicates work and can lead to inconsistent interpretations.
Changes to upstream interfaces, data availability and historical values also
make previous analyses difficult to reproduce.

The platform centralizes data acquisition, validation, standardization and
versioning. It preserves source data and its history, providing downstream
applications with shared, consistent and traceable datasets. Consumers can
access the latest data, reproduce a specific dataset version and retrieve
information as it was known at a historical point in time.

## Data Flow

```mermaid
sequenceDiagram
    participant P as Provider
    participant C as Collector
    participant S as Storage
    participant R as Reader
    participant D as Downstream project
    P->>C: Source data
    C->>S: Archive original input and provenance
    C->>C: Standardize, validate and identify revisions
    C->>S: Publish a verified release
    D->>R: Request latest or pinned release
    R->>S: Resolve the release and read its records
    S-->>R: Records and metadata
    R-->>D: Query result and release ID
```

## Code Map

This is the target layout for the Quantitative Data Platform (QDP). During migration,
look in `src/asset_data/` for the platform, `src/quant_data_client/` for the release
reader and `src/asset_data_client/` for PostgreSQL compatibility.

```text
.
├── .github/workflows/         Automated checks and collection triggers
├── config/
│   ├── datasets/              Dataset definitions and contracts by business domain
│   │   ├── calendars/         Trading sessions and economic release dates
│   │   ├── macro/             Economic indicators by country or region and topic
│   │   ├── equities/          Stock prices, company profiles and financial statements
│   │   ├── fixed_income/      Bond terms, yield curves and credit spreads
│   │   ├── commodities/       Commodity spot prices and inventories
│   │   ├── derivatives/       Futures and options contracts and prices
│   │   ├── fx/                Exchange rates by currency pair
│   │   ├── indices/           Index levels, constituents and weights
│   │   ├── funds/             Fund holdings and net asset values
│   │   └── crypto/            Cryptoasset prices and volumes by trading venue
│   ├── fields/                Shared field types, descriptions and constraints
│   ├── providers/             Source identities, access methods and usage terms
│   ├── quality/               Reusable checks and thresholds
│   └── schedules/             Collection windows, retries and catch-up policies
├── docs/                      Architecture and operating guides
├── scripts/                   Migration and operational tools
├── src/
│   ├── qdp/                   Platform and collector
│   │   ├── metadata/          Dataset registry and schema resolution
│   │   ├── providers/         Provider-specific requests and response parsing
│   │   ├── calendars/         Session and release date calculations
│   │   ├── ingestion/         Raw archives, revision detection and source freshness
│   │   ├── transform/         Identifier, unit and time normalization
│   │   ├── quality/           Contract validation and data quality checks
│   │   ├── publication/       Snapshot assembly, verification and rollback
│   │   ├── catalog/           Release manifests and current version pointers
│   │   ├── storage/           Object access and Parquet I/O
│   │   ├── orchestration/     Job planning, checkpoints and recovery
│   │   ├── cli/               Operator commands
│   │   └── settings.py        Runtime configuration
│   └── qdp_client/            Read-only dataset discovery and queries
└── tests/                     Source samples, module tests and dataset validation
```

| Boundary | How the modules work together |
|---|---|
| Definition | Each dataset declares its own contract and source mapping. Metadata resolves shared fields into the schema used for validation, storage and discovery. |
| Scheduling | Orchestration uses calendar lookups and scheduling policies to decide when to run ingestion. Downstream projects can also query calendar datasets. |
| Collection | Ingestion archives provider responses before parsing, then coordinates transformation and quality checks. Provider-specific formats stay inside providers. |
| Publication | The publisher writes and verifies snapshot files through storage. The catalog makes a release visible by atomically updating its pointer. |
| Consumption | The client resolves releases through the catalog and reads their data and metadata without running the collector. Downstream projects own analytical models and signals. |

### Source-backed dataset admission

Check a representative sample against the contract's business key, units and time semantics.
Review any mismatch before approving a mapping. Verify the mapping with a source sample test.

## Architecture Invariants

- **Provenance.** Published records must be traceable to their inputs. Keep credentials
  out of logs and archived request metadata.
- **Quality.** Exclude failed or quarantined batches from published data. Preserve each
  source's outcome even when other sources succeed.
- **Reproducibility.** Raw captures and published releases are immutable. Corrections
  preserve prior versions. A pinned release survives both later publications and rollbacks.
- **Time.** A historical query must exclude information unavailable at its cutoff.
  An observation date alone cannot establish when a value became known.
- **Concurrency.** A stale writer must never overwrite a newer release pointer or checkpoint.
- **Recovery.** If a job published before its checkpoint failed, a retry must recover that
  release without publishing the same task again.

