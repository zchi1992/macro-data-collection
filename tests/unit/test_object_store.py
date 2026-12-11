from datetime import UTC, datetime
from hashlib import sha256
from threading import Thread

import boto3
import pytest
from moto.moto_server.werkzeug_app import create_backend_app
from werkzeug.serving import make_server

from asset_data.settings import Settings
from asset_data.storage.object_store import DigestMismatch, S3ObjectStore, WriteConflict, raw_key


def test_conditional_writes_and_checksum_over_s3_http():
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
        bucket = "storage-test"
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
        body = b"unchanged source response"
        first = store.put_immutable("raw/item", body, {"parser": "1"})
        assert first.sha256 == sha256(body).hexdigest()
        assert store.put_immutable("raw/item", body, {"parser": "1"}) == first
        with pytest.raises(WriteConflict):
            store.put_immutable("raw/item", b"changed", {})
        assert store.get("raw/item") == body
        original = store.compare_and_swap("catalog/latest", b"initial", None)
        with pytest.raises(WriteConflict):
            store.compare_and_swap("catalog/latest", b"second initializer", None)
        assert store.get_versioned("catalog/latest") == (b"initial", original)
        store.compare_and_swap("catalog/latest", b"winner", original)
        with pytest.raises(WriteConflict):
            store.compare_and_swap("catalog/latest", b"loser", original)
        assert store.get("catalog/latest") == b"winner"
        with pytest.raises(FileNotFoundError):
            store.get("absent")
        s3.put_object(
            Bucket=bucket,
            Key="staging/raw/item",
            Body=b"corrupt",
            Metadata={"sha256": first.sha256},
        )
        with pytest.raises(DigestMismatch):
            store.get("raw/item")
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


def test_raw_key_uses_ingestion_date():
    body = b"January trade"
    key = raw_key("coinbase", "daily", datetime(2026, 12, 1, tzinfo=UTC), "backfill", body)
    assert key == f"raw/coinbase/daily/ingest_date=2026-12-01/backfill/{sha256(body).hexdigest()}"
    with pytest.raises(ValueError):
        raw_key("coinbase", "../escape", datetime(2026, 12, 1, tzinfo=UTC), "backfill", body)
