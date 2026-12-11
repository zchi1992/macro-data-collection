"""Content-verified immutable objects and conditional mutable pointers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from threading import Lock
from typing import TYPE_CHECKING, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from asset_data.settings import Settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client


class WriteConflict(RuntimeError):
    """An immutable key is occupied or a mutable version has changed."""


class DigestMismatch(ValueError):
    """Stored bytes differ from their SHA-256."""


@dataclass(frozen=True)
class StoredObject:
    key: str
    sha256: str
    etag: str


class ObjectStore(Protocol):
    def put_immutable(self, key: str, body: bytes, metadata: Mapping[str, str]) -> StoredObject: ...
    def get(self, key: str) -> bytes: ...
    def get_versioned(self, key: str) -> tuple[bytes, str]: ...
    def compare_and_swap(self, key: str, body: bytes, expected_etag: str | None) -> str: ...


def key_segment(value: str) -> str:
    if not value or "/" in value or "\\" in value or value in {".", ".."}:
        raise ValueError(f"Invalid object key component: {value!r}")
    return value


def raw_key(
    source_id: str, source_dataset: str, ingested_at: datetime, run_id: str, body: bytes
) -> str:
    if ingested_at.utcoffset() is None:
        raise ValueError("Raw ingestion time must be timezone-aware")
    day = ingested_at.astimezone(UTC).date()
    return (
        f"raw/{key_segment(source_id)}/{key_segment(source_dataset)}/ingest_date={day}/"
        f"{key_segment(run_id)}/{sha256(body).hexdigest()}"
    )


class MemoryObjectStore:
    """In-process object storage for fixture jobs."""

    def __init__(self) -> None:
        self._objects: dict[str, tuple[bytes, str]] = {}
        self._lock = Lock()

    def get_versioned(self, key: str) -> tuple[bytes, str]:
        with self._lock:
            try:
                return self._objects[key]
            except KeyError:
                raise FileNotFoundError(key) from None

    def get(self, key: str) -> bytes:
        return self.get_versioned(key)[0]

    def put_immutable(self, key: str, body: bytes, metadata: Mapping[str, str]) -> StoredObject:
        digest = sha256(body).hexdigest()
        with self._lock:
            existing, etag = self._objects.setdefault(key, (body, digest))
            if existing != body:
                raise WriteConflict(key)
        return StoredObject(key, digest, etag)

    def compare_and_swap(self, key: str, body: bytes, expected_etag: str | None) -> str:
        digest = sha256(body).hexdigest()
        with self._lock:
            current = self._objects.get(key)
            if (current[1] if current else None) != expected_etag:
                raise WriteConflict(key)
            self._objects[key] = body, digest
        return digest


class S3ObjectStore:
    def __init__(self, client: S3Client, bucket: str, *, prefix: str = "") -> None:
        self.client = client
        self.bucket = bucket
        self.prefix = prefix.rstrip("/")
        if prefix and not self.prefix:
            raise ValueError("A configured prefix must contain a directory name")
        if self.prefix:
            for part in self.prefix.split("/"):
                key_segment(part)

    @classmethod
    def from_settings(cls, settings: Settings, *, prefix: str = "") -> S3ObjectStore:
        if not (
            settings.r2_endpoint_url
            and settings.r2_bucket
            and settings.r2_access_key_id
            and settings.r2_secret_access_key
        ):
            raise ValueError("Configure the R2 endpoint, bucket, access key ID and secret key")
        client = boto3.client(  # pyright: ignore[reportUnknownMemberType]
            "s3",
            endpoint_url=settings.r2_endpoint_url,
            region_name="auto",
            aws_access_key_id=settings.r2_access_key_id,
            aws_secret_access_key=settings.r2_secret_access_key,
            config=Config(
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )
        return cls(client, settings.r2_bucket, prefix=prefix)

    def _key(self, key: str) -> str:
        for part in key.split("/"):
            key_segment(part)
        return f"{self.prefix}/{key}" if self.prefix else key

    def get_versioned(self, key: str) -> tuple[bytes, str]:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=self._key(key))
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "NoSuchKey":
                raise FileNotFoundError(key) from exc
            raise
        with response["Body"] as stream:
            body: bytes = stream.read()
        if sha256(body).hexdigest() != response.get("Metadata", {}).get("sha256"):
            raise DigestMismatch(key)
        return body, response["ETag"]

    def get(self, key: str) -> bytes:
        return self.get_versioned(key)[0]

    def _write(
        self, key: str, body: bytes, metadata: Mapping[str, str], expected_etag: str | None
    ) -> str:
        attrs = dict(metadata, sha256=sha256(body).hexdigest())
        try:
            if expected_etag is None:
                result = self.client.put_object(
                    Bucket=self.bucket,
                    Key=self._key(key),
                    Body=body,
                    Metadata=attrs,
                    IfNoneMatch="*",
                )
            else:
                result = self.client.put_object(
                    Bucket=self.bucket,
                    Key=self._key(key),
                    Body=body,
                    Metadata=attrs,
                    IfMatch=expected_etag,
                )
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") in {409, 412}:
                raise WriteConflict(key) from exc
            raise
        return result["ETag"]

    def put_immutable(self, key: str, body: bytes, metadata: Mapping[str, str]) -> StoredObject:
        try:
            etag = self._write(key, body, metadata, None)
        except WriteConflict:
            existing, etag = self.get_versioned(key)
            if existing != body:
                raise
        return StoredObject(key, sha256(body).hexdigest(), etag)

    def compare_and_swap(self, key: str, body: bytes, expected_etag: str | None) -> str:
        return self._write(key, body, {}, expected_etag)
