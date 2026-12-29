from datetime import UTC, date, datetime
from shutil import copytree

import pytest
import yaml

from asset_data.ingestion.runtime import ApiInput, CollectionRunner
from asset_data.settings import Settings
from asset_data.storage.object_store import MemoryObjectStore
from quant_data_client import QuantDataClient

DAY = date(2026, 7, 1)
NOW = datetime(2026, 7, 16, tzinfo=UTC)
SERIES = "series_observations"


def test_dataset_registry_resolves_shared_fields_without_instruments(tmp_path):
    from asset_data.metadata.registry import DatasetRegistry

    copytree("config/contracts", tmp_path / "contracts")
    registry = DatasetRegistry(tmp_path)
    assert registry.list_datasets() == ("market_bars", SERIES)
    scalar = registry.get_dataset(SERIES, 1)
    market = registry.get_dataset("market_bars", 1)
    assert scalar.fields["provider_symbol"] == market.fields["provider_symbol"]
    assert scalar.fields["provider_symbol"].description
    scalar.fields.clear()
    assert registry.get_dataset(SERIES, 1).fields
    with pytest.raises(ValueError):
        registry.get_dataset(SERIES, 2)


def test_all_public_field_definitions_can_be_referenced(tmp_path):
    from asset_data.metadata.registry import DatasetRegistry

    copytree("config/contracts", tmp_path / "contracts")
    path = tmp_path / "contracts" / SERIES / "v1.yaml"
    doc = yaml.safe_load(path.read_text())
    fields = yaml.safe_load((tmp_path / "contracts" / "fields.yaml").read_text())
    doc["fields"] = {name: {"ref": name} for name in fields}
    doc["business_key"] = ["instrument_id", "provider", "observation_date"]
    path.write_text(yaml.safe_dump(doc))
    contract = DatasetRegistry(tmp_path).get_dataset(SERIES, 1)
    assert contract.fields["observation_time"].type == "time"
    assert contract.fields["quality_flags"].type == "list[string]"
    assert "quality_status" not in contract.fields


def test_unknown_field_reference_is_rejected(tmp_path):
    from asset_data.metadata.registry import DatasetRegistry

    copytree("config/contracts", tmp_path / "contracts")
    path = tmp_path / "contracts" / SERIES / "v1.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["fields"]["value"] = {"ref": "typo"}
    path.write_text(yaml.safe_dump(doc))
    with pytest.raises(ValueError, match="typo"):
        DatasetRegistry(tmp_path).get_dataset(SERIES, 1)


def test_mapped_version_is_used_through_publication_and_pinned_reads(tmp_path):
    root = tmp_path / "config"
    copytree("config", root)
    path = root / "contracts" / SERIES / "v1.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["version"] = 2
    path.with_name("v2.yaml").write_text(yaml.safe_dump(doc, sort_keys=False))
    ref = root / "instruments.yaml"
    ref.write_text(ref.read_text().replace("contract_version: 1", "contract_version: 2"))
    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(config_root=root), fixture=True)
    release = runner.ingest(SERIES, [ApiInput("ecb", "FX_EURUSD")], DAY, DAY, "test", NOW)
    assert release.contract_version == release.outcomes["ecb"].contract_version == 2
    assert "/schema=v2/" in release.files[0].key
    client = QuantDataClient(store, release_id=release.release_id)
    assert client.get_latest_series().attrs["contract_version"] == 2
    assert client.get_latest_series()["instrument_id"].tolist() == ["FX_EURUSD"]


def test_each_request_window_preserves_its_original_capture_time():
    from decimal import Decimal

    from asset_data.domain import SeriesObservation, VintageSource

    runner = CollectionRunner(MemoryObjectStore(), Settings(), fixture=True)
    contract = runner.datasets.get_dataset(SERIES, 1)
    records = [
        SeriesObservation(
            instrument_id="FX_EURUSD",
            provider_id="ecb",
            provider_symbol="EXR/D.USD.EUR.SP00.A",
            observation_date=day,
            unit="USD_per_EUR",
            frequency="daily",
            value=Decimal("1.2"),
            observed_at=when,
            available_at=when,
            vintage_source=VintageSource.INGESTION_SNAPSHOT,
        )
        for day, when in [(DAY, NOW), (date(2026, 7, 2), NOW.replace(hour=1))]
    ]
    from asset_data.validate.batch import validate_batch

    rows = validate_batch(contract, records, NOW.replace(hour=1), runner.registry, runner.quality)
    assert [row["ingested_at"] for row in rows] == [NOW, NOW.replace(hour=1)]
    assert [row["available_at"] for row in rows] == [NOW, NOW.replace(hour=1)]


def test_mixed_contract_versions_never_share_a_release():
    runner = CollectionRunner(MemoryObjectStore(), Settings(), fixture=True)
    runner.registry.mapping_for("RATE_US_SOFR", "fred").transform_json["contract_version"] = 2
    feeds = [ApiInput(provider, "RATE_US_SOFR") for provider in ["fred", "ny_fed"]]
    with pytest.raises(ValueError, match="contract version"):
        runner.ingest(SERIES, feeds, DAY, DAY, "mixed", NOW)
    with pytest.raises(FileNotFoundError):
        runner.catalog.resolve(SERIES)
