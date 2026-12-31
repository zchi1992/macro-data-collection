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

This is the target layout for the Quantitative Data Platform (QDP). During migration,
the platform lives in `src/asset_data/`, the release reader in `src/quant_data_client/`
and the PostgreSQL compatibility client in `src/asset_data_client/`. The current
collector still reads `config/quality_rules.yaml` (target name `config/check_rules.yaml`)
and uses `config/instruments.yaml` for the existing feeds and their source mappings.
The PostgreSQL `registry sync` command still imports those rows. Replace these
dependencies before retiring `instruments.yaml`. Package renames follow migration
acceptance.

### Dataset definitions and discovery

The [dataset dictionary](datasets/index.md) covers two independent Parquet datasets.
The registry scans `config/datasets/` recursively. The filename gives the economic
category, the first key selects the region and the next key is the global dataset ID.
For example, [rates.yaml](../config/datasets/rates.yaml) groups both definitions
under `us`. Add parent directories to organize larger categories without changing
IDs, versions or storage paths.

Use `stocks`, `indices`, `commodities`, `options`, `rates`, `fx` and `economy`
as the initial categories for standard datasets. Region keys are `cn`, `us`,
`apac`, `europe`, `em` and `global`. These organize the dictionary. They do
not constrain which inputs can be archived.

The dataset definition is the contract for standard output. The registry expands
references to [shared fields](../config/fields.yaml) for validation, writing and
reading. Each release pins the resolved definition and
source references. The object path `catalog/registry/` stores those references.
The dictionary generator joins the definitions with [descriptions](datasets/descriptions.yaml).
Editing that prose leaves release metadata unchanged.

### Source mappings

Group mappings by category in `config/mappings/`, keyed by dataset ID.
Each entry selects a definition version. `sources` identifies the provider and
resource. `fields` maps output names to input fields. `series` maps API codes
to dimensions. `table` describes an input table, including one supplied as a
file. Its `columns` can map several input columns to rows of one measure.
A simple column rename needs only `fields`.

This proposed `config/mappings/rates.yaml` excerpt reproduces the legacy
source order for comparison. The PR currently schedules five Treasury
tenors and has no FRED curve job.

```yaml
us_treasury_par_yield_curve:
  version: 1
  sources:
    fred:
      resource: series_observations
      priority: 1
      fields: {observation_date: date, yield_pct: value}
      units: {yield_pct: percent}
      series:
        DGS3MO: {tenor: 3M}
        DGS2:   {tenor: 2Y}
        DGS5:   {tenor: 5Y}
        DGS10:  {tenor: 10Y}
        DGS20:  {tenor: 20Y}
        DGS30:  {tenor: 30Y}
    us_treasury:
      resource: daily_treasury_yield_curve
      priority: 20
      fields: {observation_date: NEW_DATE}
      units: {yield_pct: percent}
      table:
        value_field: yield_pct
        columns:
          BC_3MONTH: {tenor: 3M}
          BC_2YEAR:  {tenor: 2Y}
          BC_5YEAR:  {tenor: 5Y}
          BC_10YEAR: {tenor: 10Y}
          BC_20YEAR: {tenor: 20Y}
          BC_30YEAR: {tenor: 30Y}
```

For a 10Y point, `process/` reads FRED's `value` for `DGS10` or Treasury's
`BC_10YEAR`. Both produce `tenor=10Y` and `yield_pct`. The mapping declares
input units and the definition supplies output units. Preserve both sources
with their own `provider` and `provider_code`. The reader selects the lowest
priority number among eligible sources at the requested cutoff.

Generate field dependencies from these mappings and the declared inputs of
derived calculations. Show the source resource, field or code, request
transformations and unit conversions in the dictionary. Identify fields that
come from pinned reference data (`instrument_id`, `curve_id`), capture metadata
(`ingested_at`) or validation (`quality_flags`). Keep complex logic in Python.

### Target modules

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
│   │   │   ├── references.py  Source mappings, field dependencies and reference data
│   │   │   └── manifests.py   Raw archive and release manifest models
│   │   ├── providers/         Upstream requests and raw file access
│   │   ├── process/           Field mapping, reshaping and unit normalization
│   │   │   └── parsers/       Source-specific payload parsing
│   │   ├── derive/            New measures computed from pinned dataset releases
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
- **Processing boundary.** `process/` preserves the provider's measure when it
  renames fields, converts units, handles missing values or reshapes a table.
  A growth rate supplied by FRED keeps its request parameters. Computing growth
  locally, interpolating a missing tenor or calculating a 10Y minus 2Y spread
  belongs in `derive/`.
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

