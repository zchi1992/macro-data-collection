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

```mermaid
flowchart TD
    A[Pipeline plans a request] --> B[Resolve dataset definition and pin source mappings]
    B --> C[Provider fetches bytes or reads a file]
    C --> D[Release archives bytes and provenance in object storage]
    D --> E[Process parses and normalizes the archived input]
    E --> F[Validate the source batch]
    F -->|Accepted| G[Pipeline identifies revisions and gaps]
    F -->|Rejected| H[Record failure and retain the capture]
    G --> I[Release writes and verifies Parquet and manifest]
    I --> J[Conditionally advance latest]
    J --> K[Checkpoint the scheduled task]
```

Each response has its own capture time. A failed request can leave evidence
without producing a release. A retry can recover a published task from the
manifest if the checkpoint write failed.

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

This is the target layout for the Quantitative Data Platform (QDP). During migration,
the platform lives in `src/asset_data/`, the release reader in `src/quant_data_client/`
and the PostgreSQL compatibility client in `src/asset_data_client/`. The current
collector still reads `config/quality_rules.yaml` (target name `config/check_rules.yaml`)
and uses `config/instruments.yaml` for the existing feeds and their source mappings.
The PostgreSQL `registry sync` command still imports those rows.

The [dataset dictionary](datasets/index.md) covers two independent Parquet datasets.
The registry scans `config/datasets/` recursively. The filename gives the economic
category, the first key selects the region and the next key is the global dataset ID.
For example, [rates.yaml](../config/datasets/rates.yaml) groups both definitions
under `us`. Add parent directories to organize larger categories without changing
IDs, versions or storage paths.

The registry expands references to [shared fields](../config/fields.yaml) for
validation, writing and reading. Each release pins the resolved definition and
source references. The object path `catalog/registry/` stores those references.
The dictionary generator joins the definitions with [descriptions](datasets/descriptions.yaml).
Editing that prose leaves release metadata unchanged.

```text
.
├── .github/workflows/         CI, collection triggers and pull request automation
├── config/
│   ├── datasets/             Economic categories grouped internally by region
│   ├── fields.yaml           Reusable field definitions
│   ├── providers.yaml         Enabled providers and upstream request settings
│   ├── schedules.yaml         Collection windows, retries and catch-up policies
│   ├── check_rules.yaml       Adjustable quality checks, thresholds and actions
│   └── mappings/              Rules for mapping source fields and identifiers to datasets
├── docs/                      Architecture and operating guides
│   └── datasets/              Consumer-facing data dictionary and query examples
├── scripts/                   Migration and operational tools
├── src/
│   ├── qdp/
│   │   ├── metadata/          Metadata models and shared field definitions
│   │   │   ├── models.py      Dataset, field and partition models
│   │   │   ├── registry.py    Dataset discovery and contract lookup by dataset ID and version
│   │   │   ├── references.py  Provider mappings and source reference models
│   │   │   └── manifests.py   Raw archive and release manifest models
│   │   ├── providers/         Upstream requests and raw file access
│   │   ├── process/           Dataset normalization and derived calculations
│   │   │   └── parsers/       Source-specific payload parsing
│   │   ├── validate/          Contract enforcement and reusable data checks
│   │   ├── pipeline/          Scheduling, task execution, revisions and recovery
│   │   ├── release/           Raw archives, publication, catalog and rollback
│   │   ├── storage/           Object access, conditional writes and Parquet I/O
│   │   ├── utils/             Shared utilities including calendar calculations
│   │   ├── cli/               Operator commands
│   │   ├── settings.py        Runtime configuration loading and validation
│   │   └── observability.py   Logging and diagnostics
│   └── qdp_client/            Read-only dataset discovery and queries
└── tests/                     Source samples, module tests and dataset validation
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

