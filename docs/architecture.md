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

## Configuration ownership

**Give each setting one purpose and one owner.** Add a key only when a
consumer uses it to change behavior, validate input or describe a public
contract. Reference the owner by ID. Remove redundant declarations that
could disagree with the request, parser or dataset definition.

| Question | Owner |
|---|---|
| Which raw tables or series can we request? | [Provider files](../config/providers) group bare resource IDs by HTTP endpoint. |
| When do we poll and retry? | [Schedules](../config/schedules.yaml) group provider and resource references by calendar, timing and collection frequency. |
| What does a published row mean? | [Datasets](../config/datasets/rates.yaml) own observation frequency, business keys and columns. The [field dictionary](../config/fields.yaml) defines reusable column types. |
| How do source values become those columns? | [Mappings](../config/mappings/rates.yaml) select fields, units, dimensions and priorities. Python parsers implement transformations. |
| Who owns display names and descriptions? | [Reader notes](datasets/descriptions.yaml) store each dataset's `name` and `description` by ID. The [data dictionary](datasets/index.md) combines them with the schema and mappings. |

A resource is a provider's raw dataset. An endpoint is the interface used
to fetch it. FRED's `series_observations` endpoint takes one series per
request. `SOFR` and `DGS10` therefore have separate raw keys. The FRED
`series` keys in a mapping reference those resource IDs directly. Treasury
returns all maturities in one table. A new tenor on that table needs a column
mapping and coverage checks, with no extra HTTP job.

NY Fed's [Reference Rates](source_matrix.md#dataset-mapping) group includes
an all-rates search. The local resource ID `reference_rates` identifies its
complete response. The parser selects SOFR after archival.

Use `file_type: json` to request JSON from FRED. Omit `response_format`.
The parser owns decoding and the archive records the actual HTTP content type,
including unexpected responses. Credentials come from runtime settings.

The current scheduler supports daily targets on the configured calendar.
Declaring a resource alone never activates it. The rates publisher needs
one unambiguous dataset per scheduled resource. The three active resources
are Treasury's nominal curve, NY Fed reference rates and FRED SOFR.
WindPy collection requires a local terminal and remains deferred.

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
content type and digest in the capture metadata. Renaming an output leaves the raw key unchanged.
Pin the source mappings for replay. A single capture can supply several
mapped columns. Archive even unexpected responses before attempting to decode them.
The target design also allows multiple datasets to reuse a capture. The
current scheduler limits each resource to one publication target.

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

For R2 review, follow `metadata/providers.py` → `pipeline/planner.py` →
`pipeline/runtime.py` → `pipeline/sources.py` → `providers/api.py`.
The HTTP hook saves bytes through `release/archive.py`. The parsers in
`process/parsers/` read the stored input, then validation and publication
produce the release read by `quant_data_client`.

The v2 rates projection still produces `instrument_id` for existing readers.
Resource jobs and new raw manifests use provider resource identities.
PostgreSQL retains its own frozen provider and instrument files in
`asset_data/registry/`, legacy adapters and `asset_data_client`.
The `ingestion/`, `quality/` and older orchestration imports support
existing callers. The target package names `qdp` and `qdp_client` and the
derived measure pipeline remain future work.

```text
.
├── .github/workflows/
├── config/
│   ├── datasets/
│   ├── fields.yaml
│   ├── providers/
│   ├── schedules.yaml
│   ├── quality_rules.yaml
│   └── mappings/
├── docs/
│   └── datasets/
├── scripts/
├── src/
│   ├── asset_data/
│   │   ├── metadata/
│   │   │   ├── providers.py
│   │   │   ├── models.py
│   │   │   ├── registry.py
│   │   │   ├── mappings.py
│   │   │   ├── references.py
│   │   │   └── manifests.py
│   │   ├── providers/
│   │   ├── process/
│   │   │   └── parsers/
│   │   ├── validate/
│   │   ├── pipeline/
│   │   ├── release/
│   │   ├── storage/
│   │   ├── utils/
│   │   ├── cli/
│   │   ├── settings.py
│   │   └── observability.py
│   └── quant_data_client/
└── tests/
```

## Architecture Invariants

- **Observation identity.** Each standardized dataset declares a `business_key`.
  For a Treasury curve, the date and tenor identify one observation. Multiple
  providers and revisions can share that key. The reader returns one eligible
  value per key at the requested cutoff.
- **Dataset design.** Start with the economic question consumers need to answer.
  Use Kimball's distinction between dimensions and measures. Follow Tidy Data
  principles by giving each type of observational unit its own table, each
  observation a row and each variable a column.
- **Dataset boundaries.** Similar source layouts alone never justify combining
  datasets. Use views or derived datasets for consumer-specific splits, joins
  and reshaping.
- **Schema identity.** Omit `version`, `schema_id` and `schema_hash` from dataset
  and mapping YAML. Resolve shared fields and defaults, then hash the ordered
  business key, observation frequency and each public field's name, type,
  nullability and unit. Use SHA-256 over compact UTF-8 JSON with sorted object keys.
  Display names, descriptions, column order, providers, mappings, schedules and
  partition layout do not affect the hash.
- **Schema compatibility.** Store the full 64-character `schema_hash` in the release
  manifest. Use its first **8 lowercase hexadecimal characters** as `schema_id`
  in the object key (`schema=1a2b3c4d/`). Within a dataset, reject a short ID
  already bound to a different full hash. Compare full hashes before appending.
  Migrate incompatible schemas into a separate prefix. Review changes in economic
  meaning even when the fields stay the same.
- **Release identity.** Daily updates and corrections create new releases under
  the same schema. Pin each dataset's `release_id` to reproduce an analysis.
- **Registry scope.** The registry holds one current definition per dataset ID.
  Readers use the definition pinned in each release.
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

