from datetime import UTC, datetime
from hashlib import sha256
from threading import Thread
from uuid import uuid4

import boto3
import pytest
from moto.moto_server.werkzeug_app import create_backend_app
from werkzeug.serving import make_server

from asset_data.settings import Settings
from asset_data.storage.object_store import (
    DigestMismatch,
    MemoryObjectStore,
    ObjectMetadata,
    S3ObjectStore,
    StoredObject,
    WriteConflict,
    raw_key,
)
from asset_data.storage.writes import write_immutable


@pytest.fixture
def s3_store():
    server = make_server("127.0.0.1", 0, create_backend_app("s3"))
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        endpoint = f"http://127.0.0.1:{server.server_port}"
        s3 = boto3.client(
            "s3",
            endpoint_url=endpoint,
            region_name="us-east-1",
            aws_access_key_id="test",
            aws_secret_access_key="test",
        )
        bucket = f"storage-test-{uuid4().hex}"
        s3.create_bucket(Bucket=bucket)
        settings = Settings(
            r2_endpoint_url=endpoint,
            r2_bucket=bucket,
            r2_access_key_id="test",
            r2_secret_access_key="test",
        )
        store = S3ObjectStore.from_settings(settings, prefix="staging")
        with pytest.raises(ValueError, match="prefix"):
            S3ObjectStore.from_settings(settings, prefix="/")
        yield store
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


@pytest.fixture(params=["memory", "s3"])
def store(request):
    if request.param == "memory":
        return MemoryObjectStore()
    return request.getfixturevalue("s3_store")


def test_put_returns_metadata_and_get_returns_body(store):
    key = "raw/item"
    attributes = {"parser": "1", "sha256": "supplied"}
    first = store.put(key, b"initial", metadata=attributes)
    attributes["parser"] = "2"
    assert type(first) is ObjectMetadata
    assert first.key == key
    assert first.sha256 == sha256(b"initial").hexdigest()
    assert first.metadata == {"parser": "1", "sha256": first.sha256}
    item = store.get(key)
    assert isinstance(item, StoredObject)
    assert (item.key, item.etag, item.metadata) == (key, first.etag, first.metadata)
    assert item.body == b"initial"
    updated = store.put(key, b"updated")
    assert updated.etag != first.etag
    assert store.get(key).body == b"updated"
    assert "parser" not in store.get(key).metadata
    assert item.body == b"initial"


def test_conditional_writes_require_absence_or_a_matching_etag(store):
    key = "catalog/latest"
    with pytest.raises(FileNotFoundError):
        store.get(key)
    with pytest.raises(WriteConflict):
        store.replace(key, b"missing", expected_etag='"missing"')
    first = store.put_if_absent(key, b"initial", metadata={"source": "a"})
    assert store.get(key).metadata["source"] == "a"
    for body in (b"initial", b"other"):
        with pytest.raises(WriteConflict):
            store.put_if_absent(key, body)
    next_version = store.replace(key, b"winner", expected_etag=first.etag, metadata={"source": "b"})
    with pytest.raises(WriteConflict):
        store.replace(key, b"loser", expected_etag=first.etag)
    with pytest.raises(ValueError):
        store.replace(key, b"wildcard", expected_etag="*")
    item = store.get(key)
    assert item.etag == next_version.etag
    assert item.metadata["source"] == "b"
    assert item.body == b"winner"


def test_immutable_retries_accept_only_identical_bytes(store):
    write_immutable(store, "raw/item", b"initial")
    write_immutable(store, "raw/item", b"initial")
    with pytest.raises(WriteConflict):
        write_immutable(store, "raw/item", b"changed")
    assert store.get("raw/item").body == b"initial"


def test_s3_detects_corrupt_content(s3_store):
    first = s3_store.put_if_absent("raw/item", b"initial")
    s3_store.client.put_object(
        Bucket=s3_store.bucket,
        Key="staging/raw/item",
        Body=b"corrupt",
        Metadata={"sha256": first.sha256},
    )
    with pytest.raises(DigestMismatch):
        s3_store.get("raw/item")


def test_raw_key_uses_ingestion_date():
    body = b"January trade"
    key = raw_key("coinbase", "daily", datetime(2026, 12, 1, tzinfo=UTC), "backfill", body)
    assert key == f"raw/coinbase/daily/ingest_date=2026-12-01/backfill/{sha256(body).hexdigest()}"
    with pytest.raises(ValueError):
        raw_key("coinbase", "../escape", datetime(2026, 12, 1, tzinfo=UTC), "backfill", body)
