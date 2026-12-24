"""Object reads and atomic writes backed by memory or S3."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from threading import Lock
from types import MappingProxyType
from typing import TYPE_CHECKING, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from asset_data.settings import Settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_s3.type_defs import PutObjectRequestTypeDef


class WriteConflict(RuntimeError):
    """The object did not satisfy the atomic write precondition."""


class DigestMismatch(ValueError):
    """Stored bytes differ from their SHA-256."""


@dataclass(frozen=True)
class ObjectMetadata:
    key: str
    etag: str
    metadata: Mapping[str, str]

    @property
    def sha256(self) -> str:
        return self.metadata["sha256"]


@dataclass(frozen=True)
class StoredObject(ObjectMetadata):
    body: bytes


class ObjectStore(Protocol):
    def get(self, key: str) -> StoredObject:
        """Read verified bytes and their metadata together, or raise FileNotFoundError."""
        ...

    def put(
        self, key: str, body: bytes, *, metadata: Mapping[str, str] | None = None
    ) -> ObjectMetadata:
        """Create or overwrite the object and its metadata."""
        ...

    def put_if_absent(
        self, key: str, body: bytes, *, metadata: Mapping[str, str] | None = None
    ) -> ObjectMetadata:
        """Create the object atomically. Any existing key raises WriteConflict."""
        ...

    def replace(
        self,
        key: str,
        body: bytes,
        *,
        expected_etag: str,
        metadata: Mapping[str, str] | None = None,
    ) -> ObjectMetadata:
        """Replace only the observed version. A missing or stale key raises WriteConflict."""
        ...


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


class _ObjectWriter(ABC):
    """Share public write semantics while each backend enforces conditions atomically."""

    def put(
        self, key: str, body: bytes, *, metadata: Mapping[str, str] | None = None
    ) -> ObjectMetadata:
        return self._write(key, body, metadata)

    def put_if_absent(
        self, key: str, body: bytes, *, metadata: Mapping[str, str] | None = None
    ) -> ObjectMetadata:
        return self._write(key, body, metadata, if_absent=True)

    def replace(
        self,
        key: str,
        body: bytes,
        *,
        expected_etag: str,
        metadata: Mapping[str, str] | None = None,
    ) -> ObjectMetadata:
        if not expected_etag or expected_etag.strip() in {"", "*"}:
            raise ValueError("replace requires a specific ETag")
        return self._write(key, body, metadata, expected_etag=expected_etag)

    @abstractmethod
    def _write(
        self,
        key: str,
        body: bytes,
        metadata: Mapping[str, str] | None,
        *,
        if_absent: bool = False,
        expected_etag: str | None = None,
    ) -> ObjectMetadata: ...


def _attributes(body: bytes, metadata: Mapping[str, str] | None) -> dict[str, str]:
    # S3 normalizes user metadata keys to lowercase. Reserve the digest for the store.
    attrs = {k.lower(): v for k, v in (metadata or {}).items()}
    attrs["sha256"] = sha256(body).hexdigest()
    return attrs


class MemoryObjectStore(_ObjectWriter):
    """In-process object storage for fixture jobs."""

    def __init__(self) -> None:
        self._objects: dict[str, StoredObject] = {}
        self._lock = Lock()

    def get(self, key: str) -> StoredObject:
        with self._lock:
            try:
                return self._objects[key]
            except KeyError:
                raise FileNotFoundError(key) from None

    def _write(
        self,
        key: str,
        body: bytes,
        metadata: Mapping[str, str] | None,
        *,
        if_absent: bool = False,
        expected_etag: str | None = None,
    ) -> ObjectMetadata:
        attrs = MappingProxyType(_attributes(body, metadata))
        etag = attrs["sha256"]
        with self._lock:
            current = self._objects.get(key)
            if if_absent and current is not None:
                raise WriteConflict(key)
            if expected_etag is not None and (current is None or current.etag != expected_etag):
                raise WriteConflict(key)
            self._objects[key] = StoredObject(key, etag, attrs, body)
        return ObjectMetadata(key, etag, attrs)


class S3ObjectStore(_ObjectWriter):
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

    def get(self, key: str) -> StoredObject:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=self._key(key))
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "NoSuchKey":
                raise FileNotFoundError(key) from exc
            raise
        with response["Body"] as stream:
            body: bytes = stream.read()
        attrs = response.get("Metadata", {})
        if sha256(body).hexdigest() != attrs.get("sha256"):
            raise DigestMismatch(key)
        return StoredObject(key, response["ETag"], MappingProxyType(attrs), body)

    def _write(
        self,
        key: str,
        body: bytes,
        metadata: Mapping[str, str] | None,
        *,
        if_absent: bool = False,
        expected_etag: str | None = None,
    ) -> ObjectMetadata:
        attrs = _attributes(body, metadata)
        request: PutObjectRequestTypeDef = {
            "Bucket": self.bucket,
            "Key": self._key(key),
            "Body": body,
            "Metadata": attrs,
        }
        if if_absent:
            request["IfNoneMatch"] = "*"
        elif expected_etag is not None:
            request["IfMatch"] = expected_etag
        try:
            result = self.client.put_object(**request)
        except ClientError as exc:
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status in {409, 412} or (
                expected_etag is not None
                and exc.response.get("Error", {}).get("Code") == "NoSuchKey"
            ):
                raise WriteConflict(key) from exc
            raise
        return ObjectMetadata(key, result["ETag"], MappingProxyType(attrs))
