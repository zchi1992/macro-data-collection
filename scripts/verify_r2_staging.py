"""Check the staging bucket's conditional-write behavior using a disposable key."""

import argparse
from uuid import uuid4

from asset_data.settings import Settings
from asset_data.storage.object_store import S3ObjectStore, WriteConflict


def probe(settings: Settings, expected_bucket: str) -> None:
    if settings.r2_bucket != expected_bucket:
        raise ValueError("Configured bucket differs from the expected staging bucket")
    store = S3ObjectStore.from_settings(settings)
    key = f"ops/setup-probes/{uuid4().hex}"
    first = store.compare_and_swap(key, b"initial", None)
    try:
        value, etag = store.get_versioned(key)
        if (value, etag) != (b"initial", first):
            raise RuntimeError("Initial probe value or ETag differs")
        store.compare_and_swap(key, b"published", first)
        try:
            store.compare_and_swap(key, b"stale writer", first)
        except WriteConflict:
            pass
        else:
            raise RuntimeError("A stale writer replaced the staging probe")
        if store.get(key) != b"published":
            raise RuntimeError("The committed probe value changed")
    finally:
        store.client.delete_object(Bucket=expected_bucket, Key=key)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("expected_bucket", help="Exact private staging bucket name")
    args = parser.parse_args()
    probe(Settings(), args.expected_bucket)
    print(f"Staging read/write, stale-writer rejection and cleanup OK: {args.expected_bucket}")
