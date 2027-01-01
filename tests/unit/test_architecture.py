from datetime import UTC, date, datetime
from shutil import copytree

import pytest
import yaml

from asset_data.ingestion.runtime import ApiInput, CollectionRunner
from asset_data.metadata.registry import DatasetRegistry
from asset_data.settings import Settings
from asset_data.storage.object_store import MemoryObjectStore
from asset_data.storage.parquet import read_records
from quant_data_client import QuantDataClient

DAY = date(2026, 7, 1)
NOW = datetime(2026, 7, 16, tzinfo=UTC)
CURVE = "us_treasury_par_yield_curve"
FUNDING = "us_overnight_rates"


def test_dataset_registry_resolves_shared_fields_without_instruments(tmp_path):
    from shutil import copy

    copytree("config/datasets", tmp_path / "datasets")
    copy("config/fields.yaml", tmp_path)
    registry = DatasetRegistry(tmp_path)
    assert registry.list_datasets() == (FUNDING, CURVE)
    curve = registry.get_dataset(CURVE, 2)
    funding = registry.get_dataset(FUNDING, 2)
    assert curve.fields["instrument_id"] == funding.fields["instrument_id"]
    assert curve.fields["instrument_id"].type == "string"
    assert "description" not in curve.model_dump_json()
    assert "description" not in funding.model_dump_json()
    assert curve.fields["yield_pct"].unit == funding.fields["rate_pct"].unit == "percent"
    assert curve.business_key == ["observation_date", "tenor"]
    assert funding.business_key == ["observation_date", "instrument_id"]
    for definition in [curve, funding]:
        assert {"curve_id", "provider", "provider_code", "unit"}.isdisjoint(definition.fields)
        assert definition.source_key == [*definition.business_key, "provider"]
    curve.fields.clear()
    assert registry.get_dataset(CURVE, 2).fields
    for name, version in [(CURVE, 1), ("market_bars", 1), ("series_observations", 1)]:
        with pytest.raises(ValueError):
            registry.get_dataset(name, version)


@pytest.mark.parametrize("bad", ["typo", "duplicate", "key", "category", "region"])
def test_invalid_definitions_are_rejected(tmp_path, bad):
    copytree("config", tmp_path / "config")
    root = tmp_path / "config"
    path = root / "datasets/rates.yaml"
    doc = yaml.safe_load(path.read_text())
    if bad == "typo":
        doc["us"][FUNDING]["fields"]["instrument_id"] = {"ref": "typo"}
    if bad == "key":
        doc["us"][FUNDING]["business_key"] = ["release_at"]
    if bad == "duplicate":
        path = path.parent / "nested" / path.name
        path.parent.mkdir()
    if bad == "category":
        path = path.rename(path.with_name("typo.yaml"))
    if bad == "region":
        doc["typo"] = doc.pop("us")
    path.write_text(yaml.safe_dump(doc))
    with pytest.raises(ValueError):
        DatasetRegistry(root).get_dataset(FUNDING, 2)


def test_independent_physical_datasets_and_pinned_versions(tmp_path):
    root = tmp_path / "config"
    copytree("config", root)
    path = root / "datasets/rates.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["us"][FUNDING]["version"] = 3
    path.write_text(yaml.safe_dump(doc, sort_keys=False))
    ref = root / "mappings/rates.yaml"
    mappings = yaml.safe_load(ref.read_text())
    mappings[FUNDING]["version"] = 3
    ref.write_text(yaml.safe_dump(mappings))
    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(config_root=root), fixture=True)
    ids = {}
    for name, provider, instrument, version, measure in [
        (FUNDING, "ny_fed", "RATE_US_SOFR", 3, "rate_pct"),
        (CURVE, "us_treasury", "RATE_US_TSY_10Y", 2, "yield_pct"),
    ]:
        release = runner.ingest(name, [ApiInput(provider, instrument)], DAY, DAY, name, NOW)
        ids[name] = release.release_id
        assert release.contract_version == release.outcomes[provider].contract_version == version
        assert release.files[0].key.startswith(f"standard/{name}/schema=v{version}/")
        row = read_records(store, release.files[0])[0]
        assert row[measure] > 0
        assert {"curve_id", "provider", "provider_code", "unit"}.isdisjoint(row)
        assert row["quality_flags"] == []
        assert not {"value", "provider_id", "provider_symbol", "quality_status"} & row.keys()
        client = QuantDataClient(store, release_id=release.release_id)
        assert client.list_datasets() == [name]
        assert client.describe_dataset(name)["contract_version"] == version
        assert client.get_dataset(name)[measure].tolist() == [row[measure]]
    assert ids[CURVE] != ids[FUNDING]
    assert set(QuantDataClient(store).list_datasets()) == set(ids)


def test_mixed_contract_versions_never_share_a_release():
    runner = CollectionRunner(MemoryObjectStore(), Settings(), fixture=True)
    runner.registry.mapping_for("RATE_US_SOFR", "fred").transform_json["version"] = 3
    feeds = [ApiInput(provider, "RATE_US_SOFR") for provider in ["fred", "ny_fed"]]
    with pytest.raises(ValueError, match="version"):
        runner.ingest(FUNDING, feeds, DAY, DAY, "mixed", NOW)
    with pytest.raises(FileNotFoundError):
        runner.catalog.resolve(FUNDING)


def test_dictionary_matches_declared_fields_and_sources():
    import subprocess
    import sys
    from pathlib import Path

    output = subprocess.check_output(
        [sys.executable, "scripts/generate_dataset_dictionary.py"], text=True
    )
    assert Path("docs/datasets/index.md").read_text() == output


def test_duplicate_tenor_cannot_collapse_distinct_treasury_instruments(tmp_path):
    from asset_data.metadata.references import load_references
    from asset_data.release.references import pin_references, read_references

    root = tmp_path / "config"
    copytree("config", root)
    sources = load_references(root)
    sources.mapping_for("RATE_US_TSY_2Y").transform_json["tenor"] = "10Y"
    store = MemoryObjectStore()
    key = pin_references(store, sources)
    with pytest.raises(ValueError, match="tenor"):
        read_references(store, key)
    path = root / "mappings/rates.yaml"
    path.write_text(path.read_text().replace("tenor: 2Y", "tenor: 10Y"))
    with pytest.raises(ValueError, match="tenor"):
        load_references(root)


def test_loader_rejects_absent_fields_section(tmp_path):
    root = tmp_path / "config"
    copytree("config", root)
    path = root / "datasets/rates.yaml"
    path.write_text("us:\n  incomplete:\n    version: 1\n")
    with pytest.raises(ValueError, match="fields"):
        DatasetRegistry(root)


def test_new_structure_cannot_reuse_published_version(tmp_path):
    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(), fixture=True)
    feeds = [ApiInput("ny_fed", "RATE_US_SOFR")]
    first = runner.ingest(FUNDING, feeds, DAY, DAY, "first", NOW)
    root = tmp_path / "config"
    copytree("config", root)
    path = root / "datasets/rates.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["us"][FUNDING]["business_key"] = ["observation_date"]
    path.write_text(yaml.safe_dump(doc, sort_keys=False))
    changed = CollectionRunner(store, Settings(config_root=root), fixture=True)
    with pytest.raises(ValueError, match="new version"):
        changed.ingest(FUNDING, feeds, DAY, DAY, "change", NOW.replace(hour=1))
    assert runner.catalog.resolve(FUNDING).release_id == first.release_id


def test_grouped_definitions_allow_parent_directories(tmp_path):
    copytree("config", tmp_path / "config")
    root = tmp_path / "config"
    path = root / "datasets/rates.yaml"
    assert list(yaml.safe_load(path.read_text())["us"]) == [CURVE, FUNDING]
    assert "description" not in path.read_text() + (root / "fields.yaml").read_text()
    before = DatasetRegistry(root)
    nested = path.parent / "macro" / "fixed_income" / path.name
    nested.parent.mkdir(parents=True)
    path.rename(nested)
    after = DatasetRegistry(root)
    for name in (CURVE, FUNDING):
        assert after.group(name) == ("rates", "us")
        assert before.get_dataset(name) == after.get_dataset(name)


def test_repeated_key_in_category_cannot_hide_a_dataset(tmp_path):
    copytree("config", tmp_path / "config")
    path = tmp_path / "config/datasets/rates.yaml"
    path.write_text(path.read_text() + "  us_overnight_rates: {}\n")
    with pytest.raises(ValueError, match="Duplicate"):
        DatasetRegistry(tmp_path / "config")


def test_legacy_key_is_read_but_only_business_key_is_written():
    from asset_data.metadata.manifests import DatasetRelease
    from asset_data.metadata.models import DatasetDefinition

    snapshot = DatasetRegistry().get_dataset(CURVE).model_dump()
    snapshot["primary_key"] = snapshot.pop("business_key")
    release = DatasetRelease.model_validate(
        dict(dataset_id=CURVE, release_id="old", files=[], contract_snapshot=snapshot)
    )
    current = release.model_dump()["contract_snapshot"]
    assert current["business_key"] == ["observation_date", "tenor"]
    assert "primary_key" not in current
    with pytest.raises(ValueError, match="primary_key"):
        DatasetDefinition.model_validate(snapshot | {"business_key": ["tenor"]})


def test_older_v1_snapshots_with_prose_are_readable():
    from asset_data.metadata.manifests import DatasetRelease

    snapshot = DatasetRegistry().get_dataset(FUNDING).model_dump()
    snapshot["primary_key"] = snapshot.pop("business_key")
    snapshot["version"] = 1
    for name in ("provider", "provider_code", "unit"):
        snapshot["fields"][name] = {"type": "string"}
    snapshot["description"] = "Original SOFR notes"
    snapshot["fields"]["rate_pct"]["description"] = "Original field notes"
    release = DatasetRelease.model_validate(
        dict(dataset_id=FUNDING, release_id="old", files=[], contract_snapshot=snapshot)
    )
    assert release.contract_snapshot.measure == "rate_pct"
    assert "description" not in release.model_dump_json()


def test_v2_reader_replays_v1_columns_and_rejects_mixed_publication(tmp_path):
    from decimal import Decimal

    from asset_data.metadata.manifests import DatasetRelease
    from asset_data.release.references import pin_references
    from asset_data.storage.parquet import write_partitions

    root = tmp_path / "config"
    copytree("config", root)
    path = root / "datasets/rates.yaml"
    definitions = yaml.safe_load(path.read_text())
    curve = definitions["us"][CURVE]
    curve["version"] = 1
    for name in ("provider", "provider_code", "unit", "curve_id"):
        curve["fields"][name] = {"type": "string"}
    path.write_text(yaml.safe_dump(definitions))
    mapping = root / "mappings/rates.yaml"
    sources = yaml.safe_load(mapping.read_text())
    sources[CURVE]["version"] = 1
    mapping.write_text(yaml.safe_dump(sources))
    legacy = CollectionRunner(MemoryObjectStore(), Settings(config_root=root), fixture=True)
    for feed in legacy.registry.mappings:
        if feed.transform_json["dataset_id"] == CURVE:
            feed.transform_json = {
                "dataset_id": CURVE,
                "version": 1,
                "curve_id": "US_TREASURY_PAR",
                "tenor": feed.transform_json["tenor"],
            }
    feeds = [ApiInput("us_treasury", "RATE_US_TSY_10Y")]
    row = dict(
        instrument_id="RATE_US_TSY_10Y",
        observation_date=DAY,
        ingested_at=NOW,
        provider="us_treasury",
        provider_code="BC_10YEAR",
        unit="percent",
        curve_id="US_TREASURY_PAR",
        tenor="10Y",
        yield_pct=Decimal("4.25"),
        quality_flags=[],
    )
    files = write_partitions(
        legacy.store, legacy.datasets.get_dataset(CURVE, 1), [row], registry=legacy.registry
    )
    release = DatasetRelease(
        dataset_id=CURVE,
        release_id="old",
        contract_version=1,
        files=files,
        registry_key=pin_references(legacy.store, legacy.registry),
    )
    legacy.catalog.publish(CURVE, release)
    pinned = QuantDataClient(legacy.store, release_id=release.release_id)
    frame = pinned.get_dataset(CURVE, version=1)
    assert frame[["curve_id", "provider", "provider_code", "unit"]].values.tolist() == [
        ["US_TREASURY_PAR", "us_treasury", "BC_10YEAR", "percent"]
    ]
    current = CollectionRunner(legacy.store, Settings(), fixture=True)
    with pytest.raises(ValueError, match="isolated prefix"):
        current.ingest(CURVE, feeds, DAY, DAY, "new", NOW)
    assert current.catalog.resolve(CURVE).release_id == release.release_id
