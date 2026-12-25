"""Write contract-typed, content-addressed files and verify their manifest entries."""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from hashlib import sha256
from io import BytesIO
from typing import Any, Literal, cast

import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import BaseModel, Field

from asset_data.contracts import DatasetContract, validate_record
from asset_data.registry.loader import Registry
from asset_data.storage.object_store import DigestMismatch, ObjectStore, key_segment
from asset_data.storage.writes import write_immutable

type Layout = Literal["unpartitioned", "year", "year_month"]


class ParquetFile(BaseModel):
    key: str
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    row_count: int = Field(gt=0)
    min_date: date
    max_date: date
    partition_values: dict[str, str]
    layout: Layout


def _schema(contract: DatasetContract) -> pa.Schema:
    types = {
        "string": pa.string(),
        "date": pa.date32(),
        "timestamp": pa.timestamp("us", tz="UTC"),
        "decimal": pa.decimal128(38, 12),
        "integer": pa.int64(),
    }
    return pa.schema(
        [
            pa.field(name, types[field.type], nullable=field.nullable)
            for name, field in contract.fields.items()
        ]
    )


def _partition(layout: Layout, day: date) -> dict[str, str]:
    if layout == "unpartitioned":
        return {}
    values = {"year": f"{day.year:04d}"}
    if layout == "year_month":
        values["month"] = f"{day.month:02d}"
    return values


def _file_key(contract: DatasetContract, partition: dict[str, str], digest: str) -> str:
    parts = [f"{key}={value}" for key, value in partition.items()]
    return "/".join(
        [
            "standard",
            key_segment(contract.dataset_id),
            f"schema=v{contract.version}",
            *parts,
            f"{digest}.parquet",
        ]
    )


def write_partitions(
    store: ObjectStore,
    contract: DatasetContract,
    records: Iterable[Mapping[str, object]],
    *,
    registry: Registry | None = None,
) -> list[ParquetFile]:
    date_field = contract.partition.date_field
    layout = contract.partition.layout
    groups: defaultdict[tuple[tuple[str, str], ...], list[dict[str, object]]] = defaultdict(list)
    for row in records:
        validate_record(contract, row, registry=registry)
        day = cast(date, row[date_field])
        groups[tuple(_partition(layout, day).items())].append(dict(row))
    schema = _schema(contract)
    files: list[ParquetFile] = []
    for parts, rows in sorted(groups.items()):
        table = pa.Table.from_pylist(rows, schema=schema)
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


def verify_file(
    store: ObjectStore,
    contract: DatasetContract,
    file: ParquetFile,
    *,
    registry: Registry | None = None,
) -> None:
    parquet = _open_file(store, file)
    if parquet.schema_arrow != _schema(contract):
        raise ValueError(f"Parquet schema differs from contract: {file.key}")
    if parquet.metadata.num_rows != file.row_count:
        raise ValueError(f"Incorrect row count: {file.key}")
    rows = parquet.read().to_pylist()  # pyright: ignore[reportUnknownMemberType]
    for row in rows:
        validate_record(contract, row, registry=registry)
    days = [cast(date, row[contract.partition.date_field]) for row in rows]
    if (min(days), max(days)) != (file.min_date, file.max_date):
        raise ValueError(f"Incorrect date bounds: {file.key}")
    partition = _partition(file.layout, min(days))
    if partition != _partition(file.layout, max(days)) or partition != file.partition_values:
        raise ValueError(f"Incorrect partition: {file.key}")
    if _file_key(contract, partition, file.sha256) != file.key:
        raise ValueError(f"Malformed standard object key: {file.key}")
