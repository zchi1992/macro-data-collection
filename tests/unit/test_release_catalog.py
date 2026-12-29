from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from threading import Barrier

import pytest

from asset_data.contracts import load_contract
from asset_data.registry.loader import load_registry
from asset_data.storage.catalog import DatasetRelease, ReleaseCatalog, SourceOutcome
from asset_data.storage.object_store import DigestMismatch, MemoryObjectStore, WriteConflict
from asset_data.storage.parquet import write_partitions


def test_pointer_with_missing_target_reports_catalog_corruption():
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    with pytest.raises(FileNotFoundError):
        catalog.resolve("market_bars")
    pointer = (
        b'{"release_id":"lost","manifest_key":"catalog/market_bars/releases/lost.json",'
        b'"schema_version":1}'
    )
    store.put_if_absent("catalog/market_bars/latest.json", pointer)
    with pytest.raises(ValueError, match="manifest"):
        catalog.resolve("market_bars")


def test_release_with_date_metadata_can_be_published_and_replayed():
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    contract = load_contract("market_bars", 1)
    day = date(2026, 1, 1)
    release = DatasetRelease(
        dataset_id="market_bars",
        release_id="jan",
        files=write_partitions(store, contract, [make_bar(day)]),
        outcomes={"coinbase": SourceOutcome(status="success", target_period=day)},
    )
    catalog.publish("market_bars", release)
    catalog.publish("market_bars", release)
    assert catalog.resolve("market_bars").model_dump(mode="json") == release.model_dump(mode="json")


def make_bar(day):
    when = datetime.combine(day, datetime.min.time(), UTC)
    return {
        "instrument_id": "CRYPTO_BTCUSD",
        "provider_id": "coinbase",
        "provider_symbol": "BTC-USD",
        "session_date": day,
        "bar_time_utc": when,
        "venue": "coinbase",
        "interval": "1d",
        "currency": "USD",
        "price_type": "spot",
        "open": Decimal("102"),
        "high": Decimal("110"),
        "low": Decimal("100"),
        "close": Decimal("108"),
        "volume": Decimal("1234.5"),
        "available_at": datetime(2026, 12, 1, tzinfo=UTC),
        "ingested_at": datetime(2026, 12, 1, tzinfo=UTC),
        "vintage_source": "ingestion_snapshot",
        "quality_status": "valid",
    }


def test_failed_publish_preserves_previous_release(monkeypatch):
    store = MemoryObjectStore()
    contract = load_contract("market_bars", 1)
    catalog = ReleaseCatalog(store)
    files = write_partitions(store, contract, [make_bar(date(2026, 1, 1))])
    previous = DatasetRelease(dataset_id="market_bars", release_id="first", files=files)
    catalog.publish("market_bars", previous)
    files = files + write_partitions(store, contract, [make_bar(date(2026, 2, 1))])
    successor = DatasetRelease(
        dataset_id="market_bars",
        release_id="second",
        parent_release_id="first",
        files=files,
    )

    def fail_before_pointer(*args, **kwargs):
        assert store.get("catalog/market_bars/releases/second.json").body
        raise OSError("interrupted")

    monkeypatch.setattr(store, "replace", fail_before_pointer)
    with pytest.raises(OSError, match="interrupted"):
        catalog.publish("market_bars", successor)
    assert catalog.resolve("market_bars") == previous


def test_stale_writer_reloads_before_adding_its_partition(monkeypatch):
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    contract = load_contract("market_bars", 1)
    parts = [write_partitions(store, contract, [make_bar(date(2026, m, 1))])[0] for m in [1, 2, 3]]
    first = DatasetRelease(dataset_id="market_bars", release_id="first", files=parts[:1])
    catalog.publish("market_bars", first)
    winner = first.model_copy(
        update={"release_id": "win", "parent_release_id": "first", "files": parts[:2]}
    )
    loser = first.model_copy(
        update={"release_id": "lose", "parent_release_id": "first", "files": parts[::2]}
    )
    barrier = Barrier(2)
    original = store.replace

    def update_together(*args, **kwargs):
        barrier.wait(timeout=10)
        return original(*args, **kwargs)

    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=2) as pool:
        patch.setattr(store, "replace", update_together)
        attempts = [
            (release, pool.submit(catalog.publish, "market_bars", release))
            for release in (winner, loser)
        ]
        successes = [release for release, future in attempts if future.exception() is None]
        conflicts = [
            release for release, future in attempts if isinstance(future.exception(), WriteConflict)
        ]
    assert len(successes) == len(conflicts) == 1
    updated = catalog.resolve("market_bars")
    assert updated == successes[0]
    retry = conflicts[0].model_copy(
        update={
            "release_id": "retry",
            "parent_release_id": updated.release_id,
            "files": [*updated.files, conflicts[0].files[-1]],
        }
    )
    catalog.publish("market_bars", retry)
    assert sorted(file.key for file in catalog.resolve("market_bars").files) == sorted(
        file.key for file in parts
    )


def test_invalid_file_bounds_cannot_enter_release():
    store = MemoryObjectStore()
    contract = load_contract("market_bars", 1)
    catalog = ReleaseCatalog(store)
    files = write_partitions(store, contract, [make_bar(date(2026, 1, 1))])
    files[0] = files[0].model_copy(update={"max_date": date(2026, 1, 2)})
    bad = DatasetRelease(dataset_id="market_bars", release_id="invalid", files=files)
    with pytest.raises(ValueError):
        catalog.publish("market_bars", bad)
    with pytest.raises(FileNotFoundError):
        catalog.resolve("market_bars")


@pytest.mark.parametrize("change_quality", [False, True])
def test_successor_cannot_drop_a_partition_or_overwrite_a_version(change_quality):
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    contract = load_contract("market_bars", 1)
    jan, feb = [make_bar(date(2026, month, 1)) for month in (1, 2)]
    prior = write_partitions(store, contract, [jan, feb])
    catalog.publish(
        "market_bars", DatasetRelease(dataset_id="market_bars", release_id="v1", files=prior)
    )
    replacement = prior[1:]
    if change_quality:
        replacement += write_partitions(store, contract, [jan | {"quality_status": "warning"}])
    proposed = DatasetRelease(
        dataset_id="market_bars", release_id="v2", parent_release_id="v1", files=replacement
    )
    with pytest.raises(ValueError, match="history"):
        catalog.publish("market_bars", proposed)
    assert catalog.resolve("market_bars").release_id == "v1"


def test_publication_validates_custom_registry_snapshot():
    contract = load_contract("market_bars", 1)
    registry = load_registry(Path("config"))
    registry.mapping_for("CRYPTO_BTCUSD", "coinbase").provider_symbol = "CUSTOM-USD"
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    row = make_bar(date(2026, 1, 1)) | {"provider_symbol": "CUSTOM-USD"}
    files = write_partitions(store, contract, [row], registry=registry)
    key = f"catalog/registry/{registry.version}.json"
    store.put_if_absent(key, registry.model_dump_json().encode())
    release = DatasetRelease(
        dataset_id="market_bars", release_id="custom", registry_key=key, files=files
    )
    catalog.publish("market_bars", release)
    assert catalog.resolve("market_bars").registry_key == key


def test_recovery_verifies_ancestor_and_rejects_stale_pointer_etag():
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    dataset = "market_bars"
    files = write_partitions(store, load_contract(dataset, 1), [make_bar(date(2026, 1, 1))])
    known_good = DatasetRelease(dataset_id=dataset, release_id="good", files=files)
    catalog.publish(dataset, known_good)
    old_etag = store.get("catalog/market_bars/latest.json").etag
    next_release = known_good.model_copy(update={"release_id": "new", "parent_release_id": "good"})
    catalog.publish(dataset, next_release)
    with pytest.raises(WriteConflict):
        catalog.recover(dataset, "good", expected_release_id="stale")
    catalog.recover(dataset, "good", expected_release_id="new")
    assert catalog.resolve(dataset) == known_good
    assert catalog.resolve(dataset, "new") == next_release
    with pytest.raises(WriteConflict):
        store.replace("catalog/market_bars/latest.json", b"stale update", expected_etag=old_etag)


def test_recovery_fails_if_old_file_content_changed():
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    dataset = "market_bars"
    contract = load_contract(dataset, 1)
    first = write_partitions(store, contract, [make_bar(date(2026, 1, 1))])
    catalog.publish(dataset, DatasetRelease(dataset_id=dataset, release_id="old", files=first))
    compact = contract.model_copy(
        update={"partition": contract.partition.model_copy(update={"layout": "unpartitioned"})}
    )
    latest = DatasetRelease(
        dataset_id=dataset,
        release_id="new",
        parent_release_id="old",
        files=write_partitions(store, compact, [make_bar(date(2026, m, 1)) for m in (1, 2)]),
    )
    catalog.publish(dataset, latest)
    store.put(first[0].key, b"corrupted")
    with pytest.raises(DigestMismatch):
        catalog.recover(dataset, "old", expected_release_id="new")
    assert catalog.resolve(dataset) == latest


@pytest.mark.parametrize("status", ["quarantined", "missing", "unavailable", "stale"])
def test_direct_publication_rejects_unusable_records(status):
    store = MemoryObjectStore()
    contract = load_contract("market_bars", 1)
    row = dict(make_bar(date(2026, 1, 1)), quality_status=status)
    files = write_partitions(store, contract, [row])
    candidate = DatasetRelease(dataset_id="market_bars", release_id="invalid", files=files)
    with pytest.raises(ValueError, match="quality"):
        ReleaseCatalog(store).publish("market_bars", candidate)
    with pytest.raises(FileNotFoundError):
        ReleaseCatalog(store).resolve("market_bars")
