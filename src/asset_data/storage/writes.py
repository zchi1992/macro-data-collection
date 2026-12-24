"""Write policies shared by the collector, publisher and migration tool."""

from asset_data.storage.object_store import ObjectMetadata, ObjectStore, WriteConflict


def write_immutable(store: ObjectStore, key: str, body: bytes) -> None:
    """Accept a retried archive or publication only if its bytes match."""
    try:
        store.put_if_absent(key, body)
    except WriteConflict:
        if store.get(key).body != body:
            raise


def write_if_unchanged(
    store: ObjectStore, key: str, body: bytes, *, expected_etag: str | None
) -> ObjectMetadata:
    """Create a previously absent pointer or replace the exact version observed."""
    if expected_etag is None:
        return store.put_if_absent(key, body)
    return store.replace(key, body, expected_etag=expected_etag)
