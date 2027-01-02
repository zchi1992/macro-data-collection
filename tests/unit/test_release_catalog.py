from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from threading import Barrier

import pytest

from asset_data.metadata.references import load_references
from asset_data.metadata.registry import DatasetRegistry
from asset_data.storage.catalog import DatasetRelease, ReleaseCatalog, SourceOutcome
from asset_data.storage.object_store import DigestMismatch, MemoryObjectStore, WriteConflict
from asset_data.storage.parquet import write_partitions


def test_pointer_with_missing_target_reports_catalog_corruption():
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    with pytest.raises(FileNotFoundError):
        catalog.resolve("us_overnight_rates")
    pointer = (
        b'{"release_id":"lost","manifest_key":"catalog/us_overnight_rates/releases/lost.json",'
        b'"schema_version":1}'
    )
    store.put_if_absent("catalog/us_overnight_rates/latest.json", pointer)
    with pytest.raises(ValueError, match="manifest"):
        catalog.resolve("us_overnight_rates")


def test_release_with_date_metadata_can_be_published_and_replayed():
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    contract = DatasetRegistry().get_dataset("us_overnight_rates", 2)
    day = date(2026, 1, 1)
    release = DatasetRelease(
        contract_version=2,
        dataset_id="us_overnight_rates",
        release_id="jan",
        files=write_partitions(store, contract, [make_rate(day)]),
        outcomes={"ny_fed": SourceOutcome(status="success", target_period=day)},
    )
    catalog.publish("us_overnight_rates", release)
    catalog.publish("us_overnight_rates", release)
    assert catalog.resolve("us_overnight_rates").model_dump(mode="json") == release.model_dump(
        mode="json"
    )


def make_rate(day):
    return {
        "instrument_id": "RATE_US_SOFR",
        "provider": "ny_fed",
        "provider_code": "525",
        "observation_date": day,
        "rate_pct": Decimal("3.68"),
        "ingested_at": datetime(2026, 12, 1, tzinfo=UTC),
        "quality_flags": [],
    }


@pytest.mark.parametrize("missing", [True, False])
def test_manifest_requires_the_full_matching_schema_hash(missing):
    import json

    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    contract = DatasetRegistry().get_dataset("us_overnight_rates")
    release = DatasetRelease(
        contract_version=2,
        dataset_id=contract.dataset_id,
        release_id="jan",
        files=write_partitions(store, contract, [make_rate(date(2026, 1, 1))]),
    )
    catalog.publish(contract.dataset_id, release)
    key = f"catalog/{contract.dataset_id}/releases/jan.json"
    manifest = json.loads(store.get(key).body)
    assert manifest.pop("schema_hash") == contract.schema_hash
    if not missing:
        manifest["schema_hash"] = contract.schema_id + "0" * 56
    store.put(key, json.dumps(manifest).encode())
    with pytest.raises(ValueError, match="schema hash"):
        catalog.resolve(contract.dataset_id)


def test_failed_publish_preserves_previous_release(monkeypatch):
    store = MemoryObjectStore()
    contract = DatasetRegistry().get_dataset("us_overnight_rates", 2)
    catalog = ReleaseCatalog(store)
    files = write_partitions(store, contract, [make_rate(date(2026, 1, 1))])
    previous = DatasetRelease(
        contract_version=2, dataset_id="us_overnight_rates", release_id="first", files=files
    )
    catalog.publish("us_overnight_rates", previous)
    files = files + write_partitions(store, contract, [make_rate(date(2026, 2, 1))])
    successor = DatasetRelease(
        contract_version=2,
        dataset_id="us_overnight_rates",
        release_id="second",
        parent_release_id="first",
        files=files,
    )

    def fail_before_pointer(*args, **kwargs):
        assert store.get("catalog/us_overnight_rates/releases/second.json").body
        raise OSError("interrupted")

    monkeypatch.setattr(store, "replace", fail_before_pointer)
    with pytest.raises(OSError, match="interrupted"):
        catalog.publish("us_overnight_rates", successor)
    assert catalog.resolve("us_overnight_rates") == previous


def test_stale_writer_reloads_before_adding_its_partition(monkeypatch):
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    contract = DatasetRegistry().get_dataset("us_overnight_rates", 2)
    parts = [write_partitions(store, contract, [make_rate(date(2026, m, 1))])[0] for m in [1, 2, 3]]
    first = DatasetRelease(
        contract_version=2, dataset_id="us_overnight_rates", release_id="first", files=parts[:1]
    )
    catalog.publish("us_overnight_rates", first)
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
            (release, pool.submit(catalog.publish, "us_overnight_rates", release))
            for release in (winner, loser)
        ]
        successes = [release for release, future in attempts if future.exception() is None]
        conflicts = [
            release for release, future in attempts if isinstance(future.exception(), WriteConflict)
        ]
    assert len(successes) == len(conflicts) == 1
    updated = catalog.resolve("us_overnight_rates")
    assert updated == successes[0]
    retry = conflicts[0].model_copy(
        update={
            "release_id": "retry",
            "parent_release_id": updated.release_id,
            "files": [*updated.files, conflicts[0].files[-1]],
        }
    )
    catalog.publish("us_overnight_rates", retry)
    assert sorted(file.key for file in catalog.resolve("us_overnight_rates").files) == sorted(
        file.key for file in parts
    )


def test_invalid_file_bounds_cannot_enter_release():
    store = MemoryObjectStore()
    contract = DatasetRegistry().get_dataset("us_overnight_rates", 2)
    catalog = ReleaseCatalog(store)
    files = write_partitions(store, contract, [make_rate(date(2026, 1, 1))])
    files[0] = files[0].model_copy(update={"max_date": date(2026, 1, 2)})
    bad = DatasetRelease(
        contract_version=2, dataset_id="us_overnight_rates", release_id="invalid", files=files
    )
    with pytest.raises(ValueError):
        catalog.publish("us_overnight_rates", bad)
    with pytest.raises(FileNotFoundError):
        catalog.resolve("us_overnight_rates")


@pytest.mark.parametrize("change_quality", [False, True])
def test_successor_cannot_drop_a_partition_or_overwrite_a_version(change_quality):
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    contract = DatasetRegistry().get_dataset("us_overnight_rates", 2)
    jan, feb = [make_rate(date(2026, month, 1)) for month in (1, 2)]
    prior = write_partitions(store, contract, [jan, feb])
    catalog.publish(
        "us_overnight_rates",
        DatasetRelease(
            contract_version=2, dataset_id="us_overnight_rates", release_id="v1", files=prior
        ),
    )
    replacement = prior[1:]
    if change_quality:
        replacement += write_partitions(store, contract, [jan | {"quality_flags": ["rate_range"]}])
    proposed = DatasetRelease(
        contract_version=2,
        dataset_id="us_overnight_rates",
        release_id="v2",
        parent_release_id="v1",
        files=replacement,
    )
    with pytest.raises(ValueError, match="history"):
        catalog.publish("us_overnight_rates", proposed)
    assert catalog.resolve("us_overnight_rates").release_id == "v1"


def test_publication_validates_custom_registry_snapshot():
    contract = DatasetRegistry().get_dataset("us_overnight_rates", 2)
    registry = load_references(Path("config"))
    registry.mapping_for("RATE_US_SOFR", "ny_fed").provider_symbol = "CUSTOM-USD"
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    row = make_rate(date(2026, 1, 1)) | {"provider_code": "CUSTOM-USD"}
    files = write_partitions(store, contract, [row], registry=registry)
    key = f"catalog/registry/{registry.version}.json"
    store.put_if_absent(key, registry.model_dump_json().encode())
    release = DatasetRelease(
        contract_version=2,
        dataset_id="us_overnight_rates",
        release_id="custom",
        registry_key=key,
        files=files,
    )
    catalog.publish("us_overnight_rates", release)
    assert catalog.resolve("us_overnight_rates").registry_key == key


def test_recovery_verifies_ancestor_and_rejects_stale_pointer_etag():
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    dataset = "us_overnight_rates"
    files = write_partitions(
        store, DatasetRegistry().get_dataset(dataset, 2), [make_rate(date(2026, 1, 1))]
    )
    known_good = DatasetRelease(
        contract_version=2, dataset_id=dataset, release_id="good", files=files
    )
    catalog.publish(dataset, known_good)
    old_etag = store.get("catalog/us_overnight_rates/latest.json").etag
    next_release = known_good.model_copy(update={"release_id": "new", "parent_release_id": "good"})
    catalog.publish(dataset, next_release)
    with pytest.raises(WriteConflict):
        catalog.recover(dataset, "good", expected_release_id="stale")
    catalog.recover(dataset, "good", expected_release_id="new")
    assert catalog.resolve(dataset) == known_good
    assert catalog.resolve(dataset, "new") == next_release
    with pytest.raises(WriteConflict):
        store.replace(
            "catalog/us_overnight_rates/latest.json", b"stale update", expected_etag=old_etag
        )


def test_recovery_fails_if_old_file_content_changed():
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    dataset = "us_overnight_rates"
    contract = DatasetRegistry().get_dataset(dataset, 2)
    first = write_partitions(store, contract, [make_rate(date(2026, 1, 1))])
    catalog.publish(
        dataset,
        DatasetRelease(contract_version=2, dataset_id=dataset, release_id="old", files=first),
    )
    compact = contract.model_copy(
        update={"partition": contract.partition.model_copy(update={"layout": "unpartitioned"})}
    )
    latest = DatasetRelease(
        contract_version=2,
        dataset_id=dataset,
        release_id="new",
        parent_release_id="old",
        files=write_partitions(store, compact, [make_rate(date(2026, m, 1)) for m in (1, 2)]),
    )
    catalog.publish(dataset, latest)
    store.put(first[0].key, b"corrupted")
    with pytest.raises(DigestMismatch):
        catalog.recover(dataset, "old", expected_release_id="new")
    assert catalog.resolve(dataset) == latest


@pytest.mark.parametrize("status", ["quarantined", "missing", "unavailable", "stale"])
def test_direct_publication_rejects_unusable_records(status):
    store = MemoryObjectStore()
    contract = DatasetRegistry().get_dataset("us_overnight_rates", 2)
    row = dict(make_rate(date(2026, 1, 1)), quality_status=status)
    with pytest.raises(ValueError, match="quality"):
        write_partitions(store, contract, [row])
    with pytest.raises(FileNotFoundError):
        ReleaseCatalog(store).resolve("us_overnight_rates")
