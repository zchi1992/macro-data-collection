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

### Collection and publication

The target pipeline has two entry points. A source dataset starts with a
provider response or file. A derived dataset starts with published datasets.

```mermaid
flowchart TD
    A[Pin definition and source mappings] --> B[Fetch a response or read a file]
    B --> C[Archive bytes and request metadata]
    C --> D[Process archived input into standard rows]
    U[Pin each upstream release and the output definition] --> V[Derive new measures]
    D --> E[Validate each batch]
    V --> E
    E -->|Rejected| H[Record failure and retain inputs]
    E -->|Accepted| F[Identify revisions and gaps]
    F --> G[Write and verify Parquet files and the complete manifest]
    G --> I[Conditionally advance the latest pointer]
    I --> J[Checkpoint the task]
```

The provider identifies its `resource` before making a request. Archive each
response under `raw/{provider}/{resource}/ingest_date=YYYY-MM-DD/{run_id}/{sha256}`
using the UTC capture date. Keep the capture time, sanitized request parameters,
content type and digest in the capture metadata. One capture can supply several
datasets. Renaming an output leaves the raw key unchanged. No dataset definition
is required to archive an unexpected response.

### Reading a release

```mermaid
flowchart TD
    A[Downstream query] --> B[Client selects a dataset]
    B --> C[Read catalog resolves latest or a supplied release ID]
    C --> D[Read pinned schema, source metadata and matching Parquet files]
    D --> E[Apply availability cutoff, revisions and source priority]
    E --> F[Select public columns and return the release ID]
```

## Code Map

```text
.
├── .github/workflows/
├── config/
│   ├── datasets/
│   ├── fields.yaml
│   ├── providers.yaml
│   ├── schedules.yaml
│   ├── check_rules.yaml
│   └── mappings/
├── docs/
│   └── datasets/
├── scripts/
├── src/
│   ├── qdp/
│   │   ├── metadata/
│   │   │   ├── models.py
│   │   │   ├── registry.py
│   │   │   ├── mappings.py
│   │   │   ├── references.py
│   │   │   └── manifests.py
│   │   ├── providers/
│   │   ├── process/
│   │   │   ├── parsers/
│   │   │   └── derive/
│   │   ├── validate/
│   │   ├── pipeline/
│   │   ├── release/
│   │   ├── storage/
│   │   ├── utils/
│   │   ├── cli/
│   │   ├── settings.py
│   │   └── observability.py
│   └── qdp_client/
└── tests/
```

## Architecture Invariants

- **Dataset design.** Start with the economic question consumers need to answer.
  Use Kimball's distinction between dimensions and measures. Follow Tidy Data
  principles by giving each type of observational unit its own table, each
  observation a row and each variable a column.
- **Dataset boundaries.** Similar source layouts alone never justify combining
  datasets. Use views or derived datasets for consumer-specific splits, joins
  and reshaping.
- **Definition versions.** Increment `version` for changes to keys, fields, types,
  nullability, units or meaning. Keep it stable across daily updates and corrections.
  Each dataset has its own release history. Pin each release separately.
- **Registry scope.** The registry tracks dataset definitions by dataset ID and version.
  Each domain maintains instrument data in its own reference datasets, such as
  equity universe membership and bond terms. New listings and bond issues enter
  these datasets as records without a separate registry entry.
- **Dataset discovery.** Each data dictionary must tell consumers which table or
  API to query, what the fields mean, which units apply and when observations
  take effect and become available. Use AKShare, Tushare and FRED as examples.
- **Raw data preservation.** Archive each received payload and its provenance
  before parsing or transformation, even when the payload violates the expected
  schema. Stop processing that input if archiving fails. Keep unexpected formats
  available for investigation and reprocessing.
- **Processing boundary.** Preserve the provider's measure when mapping fields,
  converting units or reshaping a table. Keep request parameters for provider
  calculations. Use `process/derive/` for local calculations such as growth
  rates, interpolated yields and the 10Y minus 2Y spread.
- **Provenance.** Trace every source row to the archived bytes and pinned mapping.
  Pin every upstream release ID and calculation version for derived results.
  Replaying a calculation must never resolve a new `latest`. Keep credentials
  out of logs and archived request metadata.
- **Quality.** Exclude failed or quarantined batches from published data. Preserve each
  source's outcome even when other sources succeed.
- **Reproducibility.** Raw captures and published releases are immutable. Corrections
  preserve prior versions. A pinned release survives both later publications and rollbacks.
- **Time.** A historical query must exclude information unavailable at its cutoff.
  Use `observation_date` and optional `observation_time` for the observation.
  Set `release_at` only for a verified provider timestamp. Otherwise leave it
  null. Use verified vintage evidence at its stated precision or first capture
  for historical visibility. A derived value cannot precede any of its inputs.
- **Concurrency.** A stale writer must never overwrite a newer release pointer or checkpoint.
- **Recovery.** If a job published before its checkpoint failed, a retry must recover that
  release without publishing the same task again.
- **Migration completeness.** Account for every source table, column, version
  and raw file, including quarantined data. Verify that the archive restores
  independently of the set of datasets approved for publication.

