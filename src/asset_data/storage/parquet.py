"""Write contract-typed, content-addressed files and verify their manifest entries."""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from hashlib import sha256
from io import BytesIO
from typing import Any, cast

import pyarrow as pa
import pyarrow.parquet as pq

from asset_data.metadata.manifests import Layout, ParquetFile
from asset_data.metadata.models import DatasetDefinition
from asset_data.metadata.references import SourceReferences
from asset_data.storage.object_store import DigestMismatch, ObjectStore, WriteConflict, key_segment
from asset_data.storage.writes import write_immutable
from asset_data.validate.contracts import validate_record

type Partition = tuple[tuple[str, str], ...]


def _schema(
    contract: DatasetDefinition, metadata: dict[bytes | str, bytes | str] | None = None
) -> pa.Schema:
    types = {
        "string": pa.string(),
        "date": pa.date32(),
        "time": pa.time64("us"),
        "list[string]": pa.list_(pa.string()),
        "timestamp": pa.timestamp("us", tz="UTC"),
        "decimal": pa.decimal128(38, 12),
        "integer": pa.int64(),
    }
    return pa.schema(
        [
            pa.field(name, types[field.type], nullable=field.nullable)
            for name, field in contract.storage_fields.items()
        ],
        metadata=metadata,
    )


def _partition(layout: Layout, day: date) -> dict[str, str]:
    if layout == "unpartitioned":
        return {}
    values = {"year": f"{day.year:04d}"}
    if layout == "year_month":
        values["month"] = f"{day.month:02d}"
    return values


def schema_binding_key(contract: DatasetDefinition) -> str:
    return f"catalog/{key_segment(contract.dataset_id)}/schemas/{contract.schema_id}.sha256"


def bind_schema(store: ObjectStore, contract: DatasetDefinition) -> None:
    """Reserve the short ID atomically, including across concurrent first writers."""
    try:
        write_immutable(store, schema_binding_key(contract), contract.schema_hash.encode())
    except WriteConflict as exc:
        raise ValueError(
            f"Schema ID collision for {contract.dataset_id}/{contract.schema_id}"
        ) from exc


def _file_key(
    contract: DatasetDefinition, partition: dict[str, str], digest: str, *, legacy: bool = False
) -> str:
    parts = [f"{key}={value}" for key, value in partition.items()]
    return "/".join(
        [
            "standard",
            key_segment(contract.dataset_id),
            f"schema=v{contract.version}" if legacy else f"schema={contract.schema_id}",
            *parts,
            f"{digest}.parquet",
        ]
    )


def write_partitions(
    store: ObjectStore,
    contract: DatasetDefinition,
    records: Iterable[Mapping[str, object]],
    *,
    registry: SourceReferences | None = None,
) -> list[ParquetFile]:
    date_field = contract.partition.date_field
    layout = contract.partition.layout
    # Each file belongs to one mapping. Include it in the content digest so
    # two sources with identical observations remain independently verifiable.
    groups: defaultdict[tuple[Partition, str, str], list[dict[str, object]]] = defaultdict(list)
    for row in records:
        validate_record(contract, row, registry=registry)
        day = cast(date, row[date_field])
        parts = tuple(_partition(layout, day).items())
        groups[parts, str(row["provider"]), str(row["provider_code"])].append(dict(row))
    files: list[ParquetFile] = []
    if groups:
        bind_schema(store, contract)
    for (parts, provider, code), rows in sorted(groups.items()):
        metadata: dict[bytes | str, bytes | str] = {"qdp.schema_hash": contract.schema_hash}
        if "provider" not in contract.fields:
            metadata["qdp.provider"] = provider
            metadata["qdp.provider_code"] = code
        table = pa.Table.from_pylist(rows, schema=_schema(contract, metadata))
        buffer = BytesIO()
        pq.write_table(table, buffer, compression="zstd")  # pyright: ignore[reportUnknownMemberType]
        body = buffer.getvalue()
        digest = sha256(body).hexdigest()
        partition = dict(parts)
        key = _file_key(contract, partition, digest)
        write_immutable(store, key, body)
        days = [cast(date, row[date_field]) for row in rows]
        files.append(
            ParquetFile(
                key=key,
                sha256=digest,
                row_count=len(rows),
                min_date=min(days),
                max_date=max(days),
                partition_values=partition,
                layout=layout,
            )
        )
    return files


def _open_file(store: ObjectStore, file: ParquetFile) -> pq.ParquetFile:
    body = store.get(file.key).body
    if sha256(body).hexdigest() != file.sha256:
        raise DigestMismatch(file.key)
    return pq.ParquetFile(BytesIO(body))


def read_records(
    store: ObjectStore, file: ParquetFile, columns: Sequence[str] | None = None
) -> list[dict[str, Any]]:
    parquet = _open_file(store, file)
    projection = list(columns) if columns is not None else None
    table = parquet.read(columns=projection)  # pyright: ignore[reportUnknownMemberType]
    return table.to_pylist()


def _source_rows(parquet: pq.ParquetFile) -> list[dict[str, Any]]:
    """Attach file provenance for internal revision checks and source selection."""
    schema = parquet.schema_arrow
    metadata = schema.metadata or {}
    rows = parquet.read().to_pylist()  # pyright: ignore[reportUnknownMemberType]
    if "provider" in schema.names and "provider_code" in schema.names:
        return rows  # v1 stored both values as columns.
    try:
        provider = metadata[b"qdp.provider"].decode()
        code = metadata[b"qdp.provider_code"].decode()
    except KeyError as error:
        raise ValueError("Missing source mapping in Parquet metadata") from error
    for row in rows:
        row.update(provider=provider, provider_code=code)
    return rows


def read_source_records(store: ObjectStore, file: ParquetFile) -> list[dict[str, Any]]:
    return _source_rows(_open_file(store, file))


def verify_file(
    store: ObjectStore,
    contract: DatasetDefinition,
    file: ParquetFile,
    *,
    registry: SourceReferences | None = None,
) -> list[dict[str, Any]]:
    parquet = _open_file(store, file)
    actual = parquet.schema_arrow
    expected = _schema(contract)
    if sorted(actual.names) != sorted(expected.names) or any(
        actual.field(name) != expected.field(name)  # pyright: ignore[reportUnknownMemberType]
        for name in expected.names
    ):
        raise ValueError(f"Parquet schema differs from contract: {file.key}")
    pinned_hash = (actual.metadata or {}).get(b"qdp.schema_hash")
    if pinned_hash is not None and pinned_hash != contract.schema_hash.encode():
        raise ValueError(f"Parquet schema hash differs from contract: {file.key}")
    if parquet.metadata.num_rows != file.row_count:
        raise ValueError(f"Incorrect row count: {file.key}")
    rows = _source_rows(parquet)
    for row in rows:
        validate_record(contract, row, registry=registry)
    days = [cast(date, row[contract.partition.date_field]) for row in rows]
    if (min(days), max(days)) != (file.min_date, file.max_date):
        raise ValueError(f"Incorrect date bounds: {file.key}")
    partition = _partition(file.layout, min(days))
    if partition != _partition(file.layout, max(days)) or partition != file.partition_values:
        raise ValueError(f"Incorrect partition: {file.key}")
    if _file_key(contract, partition, file.sha256, legacy=pinned_hash is None) != file.key:
        raise ValueError(f"Malformed standard object key: {file.key}")
    return rows
