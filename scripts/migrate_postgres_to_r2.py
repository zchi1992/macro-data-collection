"""Rehearse or verify a read-only PostgreSQL snapshot in a private staging prefix."""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import zlib
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from urllib.parse import unquote, urlsplit

from sqlalchemy import (
    Connection,
    Engine,
    Numeric,
    Text,
    bindparam,
    create_engine,
    func,
    select,
    text,
)

from asset_data.domain import SeriesObservation
from asset_data.metadata.facts import history_row
from asset_data.metadata.manifests import DatasetRelease
from asset_data.metadata.models import DatasetDefinition, default_config_root
from asset_data.metadata.references import (
    InstrumentConfig,
    ProviderConfig,
    ProviderSymbolConfig,
    SourceReferences,
    load_references,
)
from asset_data.metadata.registry import CURVE, FUNDING, DatasetRegistry
from asset_data.process.normalize import standardize_record
from asset_data.release.catalog import ReleaseCatalog
from asset_data.settings import Settings
from asset_data.storage import schema
from asset_data.storage.object_store import (
    DigestMismatch,
    MemoryObjectStore,
    ObjectStore,
    S3ObjectStore,
    WriteConflict,
    key_segment,
)
from asset_data.storage.parquet import read_source_records, schema_binding_key, write_partitions
from asset_data.storage.writes import write_immutable
from asset_data.validate.contracts import PUBLISHABLE, validate_record
from quant_data_client import QuantDataClient
from quant_data_client.client import _versions

CHUNK_SIZE = 1000
STAGING_PREFIX = re.compile(r"staging/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+")
RELEASE_DATASETS = (CURVE, FUNDING)
SOURCE_KEYS = ["instrument_id", "provider_id", "observation_date"]


@dataclass(frozen=True)
class RatesScope:
    definition: DatasetDefinition
    instruments: list[str]

    @property
    def dataset_id(self) -> str:
        return self.definition.dataset_id


@dataclass
class Reconciliation:
    tables: dict[str, dict] = field(default_factory=dict)
    datasets: dict[str, dict] = field(default_factory=dict)
    raw_object_count: int = 0
    raw_digests: dict[str, str] = field(default_factory=dict)
    releases: dict[str, str] = field(default_factory=dict)
    missing_references: list[str] = field(default_factory=list)
    discrepancies: list[str] = field(default_factory=list)
    samples: list[dict] = field(default_factory=list)
    snapshot_id: str = ""

    @property
    def exit_code(self) -> int:
        return int(
            bool(
                self.missing_references
                or self.discrepancies
                or any(not query["match"] for query in self.samples)
            )
        )


def _encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _transfer(
    store: ObjectStore, key: str, body: bytes, report: Reconciliation, verify_only: bool
) -> bool:
    try:
        if not verify_only:
            write_immutable(store, key, body)
        if store.get(key).body == body:
            return True
        report.discrepancies.append(f"Stored bytes differ: {key}")
    except FileNotFoundError:
        report.missing_references.append(key)
    except (DigestMismatch, WriteConflict):
        report.discrepancies.append(f"Stored digest or immutable contents differ: {key}")
    return False


def _registry(
    connection: Connection, approved: SourceReferences, report: Reconciliation
) -> SourceReferences:
    def rows(model, table):
        statement = select(*(table.c[name] for name in model.model_fields))
        return [
            model(**row)
            for row in connection.execute(statement.order_by(*table.primary_key)).mappings()
        ]

    registry = SourceReferences(
        providers=rows(ProviderConfig, schema.providers),
        instruments=rows(InstrumentConfig, schema.instruments),
        mappings=rows(ProviderSymbolConfig, schema.provider_symbols),
    )
    definitions = {
        # SQL stored the FRED endpoint as dataset. Its series ID is the raw resource.
        (
            m.instrument_id,
            m.provider_id,
            m.provider_symbol,
            "series_observations" if m.provider_id == "fred" else m.dataset,
        ): m
        for m in approved.mappings
        if m.transform_json.get("dataset_id") in RELEASE_DATASETS
    }
    # Only add reviewed contract annotations to an exact source mapping. The SQL
    # archive retains the unmodified registry, including original priorities and dates.
    for mapping in registry.mappings:
        definition = definitions.get(
            (mapping.instrument_id, mapping.provider_id, mapping.provider_symbol, mapping.dataset)
        )
        if definition is None:
            # An old local tag cannot admit another source into a pinned rates release.
            if "dataset_id" in mapping.transform_json:
                del mapping.transform_json["dataset_id"]
                mapping.transform_json.pop("version", None)
            continue
        # Upgrade only an exact, previously admitted v1 feed in the release copy.
        # The SQL archive retains its original annotations.
        target = mapping.transform_json
        approved_target = definition.transform_json
        if (
            target.get("dataset_id") == approved_target["dataset_id"]
            and target.get("version") == 1
            and approved_target["version"] == 2
        ):
            target["version"] = 2
        for key, value in definition.transform_json.items():
            if mapping.transform_json.setdefault(key, value) != value:
                report.discrepancies.append(
                    f"Conflicting {key} for {mapping.provider_id}/{mapping.instrument_id}"
                )
    return registry


def _archive_tables(
    connection: Connection, store: ObjectStore | None, report: Reconciliation, verify_only: bool
) -> None:
    for table in schema.metadata.sorted_tables:
        # Serialize JSONB inside PostgreSQL so nested numbers never pass through
        # binary floats. Top-level NUMERIC retains its fixed scale as a string.
        columns = [
            col.cast(Text).label(col.name) if isinstance(col.type, Numeric) else col
            for col in table.c
        ]
        rows = select(*columns).subquery()
        stmt = select(func.row_to_json(rows.table_valued()).cast(Text)).order_by(
            *(rows.c[col.name] for col in table.primary_key)
        )
        result = connection.execution_options(yield_per=CHUNK_SIZE).execute(stmt).scalars()
        objects = []
        count = verified = 0
        for batch in result.partitions(CHUNK_SIZE):
            body = ("\n".join(batch) + "\n").encode()
            digest = sha256(body).hexdigest()
            key = f"legacy/{table.fullname}/{digest}.jsonl"
            # Compare the complete SQL representation, including primary keys,
            # version numbers and flags, even for rows excluded from Parquet.
            target = MemoryObjectStore() if store is None else store
            if _transfer(target, key, body, report, verify_only):
                verified += len(batch)
            objects.append({"key": key, "sha256": digest, "rows": len(batch)})
            count += len(batch)
        if count != connection.scalar(select(func.count()).select_from(table)):
            report.discrepancies.append(f"Table row count differs: {table.fullname}")
        report.tables[table.fullname] = {
            "count": count,
            "objects": objects,
            "verified_rows": verified,
        }


def _archive_raw(
    connection: Connection,
    root: Path,
    store: ObjectStore | None,
    report: Reconciliation,
    verify_only: bool,
) -> dict:
    root = root.resolve(strict=True)
    refs = {}
    for row in connection.execute(
        select(schema.payloads).order_by(schema.payloads.c.payload_id)
    ).mappings():
        source, dataset = key_segment(row["provider_id"]), key_segment(row["dataset"])
        day = row["fetched_at"].astimezone(UTC).date()
        digest = row["sha256"]
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            report.discrepancies.append(f"Invalid raw SHA-256: {row['payload_id']}")
            continue
        key = f"raw/{source}/{dataset}/ingest_date={day}/{row['run_id']}/{digest}"
        refs[row["payload_id"]] = {
            "provider_id": source,
            "dataset": dataset,
            "run_id": str(row["run_id"]),
            "params": row["request_params_json"],
        }
        # Legacy manifests contain absolute file URIs from the collector's original host.
        # Resolve only the documented archive suffix under the explicitly restored volume.
        uri = urlsplit(row["storage_uri"])
        suffix = Path(unquote(uri.path)).parts[-4:]
        if (
            uri.scheme != "file"
            or uri.netloc not in {"", "localhost"}
            or len(suffix) != 4
            or suffix[:2] != (source, dataset)
            or not re.fullmatch(r"ingestion_date=\d{4}-\d{2}-\d{2}", suffix[2])
            or suffix[3] != f"{row['payload_id']}.bin.gz"
        ):
            report.discrepancies.append(f"Unexpected local archive reference: {key}")
            continue
        path = root.joinpath(*suffix).resolve()
        if not path.is_relative_to(root):
            report.discrepancies.append(f"Raw archive path escapes its root: {key}")
            continue
        try:
            with gzip.open(path, "rb") as archive:
                body = archive.read()
        except FileNotFoundError:
            report.missing_references.append(key)
            continue
        except (gzip.BadGzipFile, EOFError, zlib.error):
            report.discrepancies.append(f"Unreadable gzip archive: {key}")
            continue
        if sha256(body).hexdigest() != digest:
            report.discrepancies.append(f"Local raw SHA-256 differs: {key}")
            continue
        report.raw_digests[key] = digest
        if store is not None:
            _transfer(store, key, body, report, verify_only)
    report.raw_object_count = len(report.raw_digests)
    # All canonical versions, including archive-only assets and rejected quality
    # statuses, must retain a matching payload from the same source.
    for table in (schema.series_observations, schema.market_bars):
        pairs = select(table.c.raw_payload_id, table.c.provider_id).distinct()
        for payload_id, provider in connection.execute(pairs.order_by(*pairs.selected_columns)):
            if payload_id not in refs:
                report.missing_references.append(f"raw.payloads/{payload_id}")
            elif refs[payload_id]["provider_id"] != provider:
                report.discrepancies.append(f"Raw source mismatch for payload {payload_id}")
    return refs


def _alfred_request(params: Mapping, symbol: str, vintage: date | None) -> bool:
    if (
        params.get("series_id") != symbol
        or str(params.get("output_type")) != "1"
        or vintage is None
    ):
        return False
    try:
        start = date.fromisoformat(params["realtime_start"])
        end = date.fromisoformat(params["realtime_end"])
    except (ValueError, TypeError, KeyError):
        return False
    return start <= vintage <= end


def _standard_files(connection, scope: RatesScope, registry, refs, store, report, verify_only):
    contract = scope.definition
    table = schema.series_observations
    keys = [table.c[name] for name in SOURCE_KEYS]
    scoped = table.c.instrument_id.in_(scope.instruments)
    unique_keys = select(*keys).where(scoped).distinct()
    eligible = table.c.quality_status.in_(PUBLISHABLE)
    stats = report.datasets[scope.dataset_id] = {
        "business_keys": connection.scalar(
            select(func.count()).select_from(unique_keys.subquery())
        ),
        "versions": connection.scalar(select(func.count()).select_from(table).where(scoped)),
        "eligible_business_keys": connection.scalar(
            select(func.count()).select_from(unique_keys.where(eligible).subquery())
        ),
        "eligible_versions": connection.scalar(
            select(func.count()).select_from(table).where(scoped, eligible)
        ),
    }
    stmt = select(table).where(scoped, eligible).order_by(*keys, table.c.version_no)
    result = connection.execution_options(yield_per=CHUNK_SIZE).execute(stmt).mappings()
    files = []
    staged_keys = set()
    runs = set()
    latest_ingestion = None
    for batch in result.partitions(CHUNK_SIZE):
        records = []
        for row in batch:
            payload = refs.get(row["raw_payload_id"])
            if payload is None or payload["provider_id"] != row["provider_id"]:
                continue  # Already reported by the complete archive audit.
            runs.add(payload["run_id"])
            source = dict(row) | {"quality_flags": row["quality_flags_json"]}
            # SQL's transaction timestamp can precede the actual insert by a UTC day.
            # Check every snapshot, including keys outside the PIT query sample.
            if source["vintage_source"] == "ingestion_snapshot":
                visible = max(row["available_at"], row["valid_from"]).date()
                if visible != row["ingested_at"].date():
                    report.discrepancies.append(
                        f"Snapshot visibility date differs for {row['series_observation_id']}"
                    )
                    continue
            if (
                source["provider_id"] == "fred"
                and source.get("vintage_source") == "provider"
                and not _alfred_request(
                    payload["params"], source["provider_symbol"], source["provider_vintage_date"]
                )
            ):
                report.discrepancies.append(
                    f"{source['provider_symbol']} official vintage lacks an archived ALFRED "
                    f"request for payload {row['raw_payload_id']}"
                )
                continue
            try:
                record = SeriesObservation.model_validate(source)
                # Legacy SQL has no contract annotations. Use the approved source mappings
                # for conversion and pin the restored registry for historical source ranking.
                standard = standardize_record(contract, record, ingested_at=row["ingested_at"])
                validate_record(contract, standard, registry=registry)
                records.append(standard)
                if latest_ingestion is None or row["ingested_at"] > latest_ingestion:
                    latest_ingestion = row["ingested_at"]
            except (ValueError, KeyError):
                row_id = row[next(iter(table.primary_key)).name]
                report.discrepancies.append(f"Contract rejected {table.fullname}/{row_id}")
        buffer = MemoryObjectStore()
        if records and not files and (verify_only or not report.exit_code):
            key = schema_binding_key(contract)
            _transfer(store, key, contract.schema_hash.encode(), report, verify_only)
        for part in write_partitions(buffer, contract, records):
            # Still count local candidates for diagnostics if the archive or ID check failed.
            if not report.exit_code or verify_only:
                _transfer(store, part.key, buffer.get(part.key).body, report, verify_only)
            files.append(part)
            for row in read_source_records(buffer, part):
                staged_keys.add(tuple(row[name] for name in contract.source_key))
    stats["staged_versions"] = sum(part.row_count for part in files)
    stats["staged_business_keys"] = len(staged_keys)
    if stats["staged_versions"] != stats["eligible_versions"]:
        report.discrepancies.append(f"Standard version count differs: {scope.dataset_id}")
    if stats["staged_business_keys"] != stats["eligible_business_keys"]:
        report.discrepancies.append(f"Standard business-key count differs: {scope.dataset_id}")
    return files, sorted(runs), latest_ingestion


def _reader_query(relation: str, columns: list[str], *, scope: str, suffix: str = ""):
    # Legacy views retain the original SQL version numbers. Subtract only
    # excluded predecessors, so an unexpected gap or order change still fails.
    # Rank before selecting a current source or applying a vintage cutoff.
    table = schema.series_observations
    primary_key = next(iter(table.primary_key)).name
    keys = ", ".join(SOURCE_KEYS)
    projection = ", ".join(
        "src.version_no - ranks.excluded AS version_no" if name == "version_no" else f"src.{name}"
        for name in columns
    )
    return text(f"""
        SELECT {projection}
        FROM {relation} src
        JOIN (
            SELECT {primary_key},
                count(*) FILTER (WHERE quality_status NOT IN :statuses)
                    OVER (PARTITION BY {keys} ORDER BY version_no) AS excluded
            FROM {table.fullname} {scope}
        ) ranks USING ({primary_key})
        WHERE src.quality_status IN :statuses {suffix}
    """).bindparams(bindparam("statuses", sorted(PUBLISHABLE), expanding=True))


def _sample_queries(
    connection: Connection, store: ObjectStore, scope: RatesScope, report: Reconciliation
) -> None:
    client = QuantDataClient(store, release_id=report.releases[scope.dataset_id])
    table = schema.series_observations
    sample = (
        select(table.c.instrument_id, table.c.observation_date)
        .where(
            table.c.instrument_id.in_(scope.instruments),
            table.c.quality_status.in_(PUBLISHABLE),
        )
        .group_by(table.c.instrument_id, table.c.observation_date)
        .order_by(
            func.count(func.distinct(table.c.provider_id)).desc(),
            func.count().desc(),
            table.c.instrument_id,
            table.c.observation_date,
        )
        .limit(5)
    )
    for instrument, day in connection.execute(sample).all():
        params = {"instrument": instrument, "day": day}
        condition = "WHERE instrument_id = :instrument AND observation_date = :day"
        columns = ["provider_id", "value", "quality_status", "version_no"]
        expected = connection.execute(
            _reader_query("read_api.v_series_history", columns, scope=condition), params
        ).mappings()

        def compare(
            kind: str,
            legacy: Iterable[Mapping],
            actual,
            *,
            vintage=None,
            instrument=instrument,
            day=day,
        ):
            def project(rows):
                selected = [
                    {
                        "provider_id": r["provider_id"],
                        "value": _number(r["value"]),
                        "quality_status": r["quality_status"],
                        "version_no": int(r["version_no"]),
                    }
                    for r in rows
                ]
                return sorted(selected, key=_encode)

            before, after = project(legacy), project(actual.to_dict("records"))
            report.samples.append(
                {
                    "kind": kind,
                    "dataset": scope.dataset_id,
                    "instrument_id": instrument,
                    "day": day.isoformat(),
                    "vintage": vintage.isoformat() if vintage else None,
                    "expected": before,
                    "actual": after,
                    "match": before == after,
                }
            )

        compare("current", expected, client.get_series_history([instrument], day, day))
        revision_query = _reader_query(
            "read_api.v_series_versions",
            [*columns, "available_at", "provider_vintage_date", "vintage_source", "valid_from"],
            scope=condition,
        )
        revisions = connection.execute(revision_query, params).mappings().all()
        compare("revisions", revisions, client.get_series_revisions(instrument, day))
        boundaries = sorted(
            {
                max(
                    row["available_at"].date(),
                    row["provider_vintage_date"]
                    if row["vintage_source"] == "provider" and row["provider_vintage_date"]
                    else row["valid_from"].date(),
                )
                for row in revisions
            }
        )
        if boundaries:
            cutoffs = {boundaries[0] - timedelta(days=1), boundaries[0], boundaries[-1]}
            as_of_query = _reader_query(
                "read_api.v_series_versions",
                columns,
                scope=condition,
                suffix="""
                    AND available_at <= :cutoff AND (
                        (vintage_source = 'provider' AND provider_vintage_date <= :vintage)
                        OR (vintage_source <> 'provider' AND valid_from <= :cutoff))
                    ORDER BY provider_priority, CASE quality_status WHEN 'valid' THEN 0
                        WHEN 'warning' THEN 1 ELSE 2 END,
                        provider_vintage_date DESC NULLS LAST, valid_from DESC LIMIT 1
                """,
            )
            for cutoff in sorted(cutoffs):
                eligible = connection.execute(
                    as_of_query,
                    params | {"cutoff": datetime.combine(cutoff, time.max, UTC), "vintage": cutoff},
                ).mappings()
                compare(
                    "point_in_time",
                    eligible,
                    client.get_series_history([instrument], day, day, vintage=cutoff),
                    vintage=cutoff,
                )


def _compare_all_rows(connection, scope: RatesScope, report, check, relation, keys, fields, staged):
    # Consume the full SQL cursor once, matching rows by their logical identities.
    # Lists let even an unexpected duplicate on the staged side surface as a discrepancy.
    remaining = defaultdict(list)
    staged_count = 0
    for row in staged:
        key = tuple(row[name] for name in keys)
        remaining[key].append(tuple(row[name] for name in fields))
        staged_count += 1
    sql_count = mismatches = 0
    examples = []
    query = _reader_query(
        relation,
        [*keys, *fields],
        scope="WHERE instrument_id IN :instruments",
        suffix=f"ORDER BY {', '.join(keys)}",
    ).bindparams(bindparam("instruments", scope.instruments, expanding=True))
    query = query.execution_options(yield_per=CHUNK_SIZE)
    for row in connection.execute(query).mappings():
        sql_count += 1
        key = tuple(row[name] for name in keys)
        candidates = remaining.get(key)
        actual = candidates.pop() if candidates else None
        if not candidates:
            remaining.pop(key, None)
        expected = tuple(row[name] for name in fields)
        if actual != expected:
            mismatches += 1
            if len(examples) < 5:
                differences = (
                    "missing from stage"
                    if actual is None
                    else ", ".join(
                        name
                        for name, sql_value, staged_value in zip(
                            fields, expected, actual, strict=True
                        )
                        if sql_value != staged_value
                    )
                )
                examples.append(f"{', '.join(map(str, key))} ({differences})")
    for key, extras in remaining.items():
        mismatches += len(extras)
        if len(examples) < 5:
            examples.append(f"{', '.join(map(str, key))} (only on stage)")
    report.datasets[scope.dataset_id][check] = {
        "sql_rows": sql_count,
        "staged_rows": staged_count,
        "mismatches": mismatches,
    }
    if mismatches:
        report.discrepancies.append(
            f"{scope.dataset_id} {check}: {mismatches} mismatched rows; example keys: "
            + " | ".join(examples)
        )


def _reconcile_all_keys(
    connection: Connection,
    store: ObjectStore,
    scope: RatesScope,
    release: DatasetRelease | None,
    report: Reconciliation,
) -> None:
    contract = scope.definition
    fields = [
        "provider_symbol",
        "quality_status",
        "ingested_at",
        "is_current",
        "value",
        "frequency",
        "vintage_source",
        "provider_vintage_date",
        "revision_number",
        "release_at",
    ]
    groups = defaultdict(list)
    for file in release.files if release else []:
        for row in read_source_records(store, file):
            key = tuple(row[name] for name in contract.source_key)
            groups[key].append(history_row(contract, row))
    # Assign reader ordinals over the staged history before provider filtering.
    version_rows = (
        row for group in groups.values() for row in _versions(group, contract, [], None)
    )
    _compare_all_rows(
        connection,
        scope,
        report,
        "versions_by_key",
        schema.series_observations.fullname,
        [*SOURCE_KEYS, "version_no"],
        fields,
        version_rows,
    )
    groups.clear()

    # Query the actual pinned reader across the complete migrated date range. Comparing
    # its selected source with the SQL view also catches fallback/ranking differences.
    keys = [key for key in SOURCE_KEYS if key != "provider_id"]
    fields = ["provider_id", "version_no", *fields]
    current = []
    if release:
        client = QuantDataClient(store, release_id=release.release_id)
        frame = client.get_series_history(
            scope.instruments,
            min(f.min_date for f in release.files),
            max(f.max_date for f in release.files),
            columns=[*keys, *fields],
        )
        current = frame.astype(object).where(frame.notna(), None).to_dict("records")
    _compare_all_rows(
        connection,
        scope,
        report,
        "current",
        "read_api.v_series_history",
        keys,
        fields,
        current,
    )


def _number(value: object) -> str:
    # Decimal.normalize() rounds to the current context (28 digits by default).
    number = format(Decimal(str(value)), "f")
    return number.rstrip("0").rstrip(".") if "." in number else number


def migrate(
    engine: Engine, raw_root: Path, store: ObjectStore | None, *, verify_only: bool = False
) -> Reconciliation:
    if engine.dialect.name != "postgresql":
        raise ValueError("The migration source must be PostgreSQL")
    if isinstance(store, S3ObjectStore) and not STAGING_PREFIX.fullmatch(store.prefix):
        raise ValueError("The migration destination must be an isolated staging/NAME prefix")
    target = MemoryObjectStore() if store is None else store
    report = Reconciliation()
    with (
        engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection,
        connection.begin(),
    ):
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        connection.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
        _archive_tables(connection, store, report, verify_only)
        inventory = {
            name: {"count": stats["count"], "objects": stats["objects"]}
            for name, stats in report.tables.items()
        }
        report.snapshot_id = sha256(_encode(inventory)).hexdigest()
        refs = _archive_raw(connection, raw_root, store, report, verify_only)
        approved = load_references(default_config_root())
        registry = _registry(connection, approved, report)
        registry_key = f"catalog/registry/{registry.version}.json"
        _transfer(target, registry_key, registry.model_dump_json().encode(), report, verify_only)
        catalog = ReleaseCatalog(target)
        definitions = DatasetRegistry()
        data = []
        # Scope SQL using approved instrument IDs, independent of staged files or
        # restored annotations. A rejected rates mapping must fail reconciliation.
        for dataset_id in RELEASE_DATASETS:
            instruments = sorted(
                {
                    m.instrument_id
                    for m in approved.mappings
                    if m.transform_json.get("dataset_id") == dataset_id
                }
            )
            scope = RatesScope(definitions.get_dataset(dataset_id), instruments)
            files, runs, created_at = _standard_files(
                connection, scope, registry, refs, target, report, verify_only
            )
            data.append((scope, files, runs, created_at))
        series = report.tables[schema.series_observations.fullname]
        bars = report.tables[schema.market_bars.fullname]
        series["out_of_scope_versions"] = series["count"] - sum(
            stats["versions"] for stats in report.datasets.values()
        )
        bars["out_of_scope_versions"] = bars["count"]
        if report.exit_code:
            return report
        candidates = []
        for scope, files, runs, created_at in data:
            dataset_id = scope.dataset_id
            try:
                existing = catalog.resolve(dataset_id)
            except FileNotFoundError:
                existing = None
            if not files:
                if existing is not None:
                    report.discrepancies.append(f"Unexpected staged publication: {dataset_id}")
                _reconcile_all_keys(connection, target, scope, None, report)
                continue
            release_id = f"migration-{dataset_id}-{report.snapshot_id}"
            report.releases[dataset_id] = release_id
            release = DatasetRelease(
                dataset_id=dataset_id,
                release_id=release_id,
                contract_snapshot=scope.definition,
                schema_hash=scope.definition.schema_hash,
                contract_version=scope.definition.version,
                files=files,
                source_runs=runs,
                registry_key=registry_key,
                created_at=created_at,
                quality_report={"migration_snapshot": report.snapshot_id},
            )
            if existing is None and verify_only:
                report.discrepancies.append(f"Missing staged publication: {dataset_id}")
                continue
            if existing is not None and existing != release:
                report.discrepancies.append(f"Expected staged release differs: {dataset_id}")
                continue
            # Pinned reads can verify this immutable candidate before the pointer moves.
            manifest_key = f"catalog/{dataset_id}/releases/{release_id}.json"
            if _transfer(
                target, manifest_key, release.model_dump_json().encode(), report, verify_only
            ):
                _sample_queries(connection, target, scope, report)
                _reconcile_all_keys(connection, target, scope, release, report)
                candidates.append(release)
        if not report.exit_code and not verify_only:
            for candidate in candidates:
                catalog.publish(candidate.dataset_id, candidate)
        if not report.exit_code and store is not None:
            _transfer(
                store,
                f"ops/migrations/{report.snapshot_id}/report.json",
                _encode(asdict(report)),
                report,
                verify_only,
            )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="rehearse entirely in memory")
    mode.add_argument("--verify-only", action="store_true", help="read existing staged objects")
    parser.add_argument("--raw-root", type=Path, required=True)
    parser.add_argument("--staging-prefix", required=True, metavar="staging/NAME")
    args = parser.parse_args()
    if not STAGING_PREFIX.fullmatch(args.staging_prefix):
        parser.error(
            "--staging-prefix must be staging/NAME (letters, digits, hyphens, underscores)"
        )
    settings = Settings()
    if "database_url" not in settings.model_fields_set:
        parser.error("Configure ASSET_DATA_DATABASE_URL for the restored database")
    target = (
        None if args.dry_run else S3ObjectStore.from_settings(settings, prefix=args.staging_prefix)
    )
    engine = create_engine(settings.database_url)
    try:
        report = migrate(engine, args.raw_root, target, verify_only=args.verify_only)
    finally:
        engine.dispose()
    print(json.dumps(asdict(report) | {"exit_code": report.exit_code}, sort_keys=True))
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
