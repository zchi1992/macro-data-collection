import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from asset_data.ingestion.file_import import ImportMapping, import_file
from asset_data.ingestion.runtime import ApiInput, CollectionRunner, FileInput, IngestionFailed
from asset_data.ingestion.sources import replay_source
from asset_data.settings import Settings
from asset_data.storage.object_store import MemoryObjectStore
from asset_data.storage.parquet import read_records

DAY = date(2026, 7, 1)
NOW = datetime(2026, 7, 2, tzinfo=UTC)


def wind_mapping() -> ImportMapping:
    return ImportMapping(
        authorized=True,
        admitted=True,
        version="synthetic-v1",
        dataset_id="series_observations",
        contract_version=1,
        symbols={"EURUSD.FX": "FX_EURUSD"},
        columns={
            "provider_symbol": "Symbol",
            "observation_date": "Date",
            "value": "Value",
            "unit": "Unit",
        },
        frequency="daily",
    )


def test_only_explicit_source_publication_times_are_retained(tmp_path: Path) -> None:
    from quant_data_client import QuantDataClient

    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(), fixture=True)
    path = tmp_path / "timestamp.csv"
    path.write_text(
        "Symbol,Date,Value,Unit,Published\n"
        "EURUSD.FX,2026-07-01,1.2,USD_per_EUR,2026-07-01T08:30:00-04:00\n"
        "EURUSD.FX,2026-07-02,1.2,USD_per_EUR,\n"
    )
    mapping = wind_mapping()
    mapping.columns["provider_code"] = mapping.columns.pop("provider_symbol")
    mapping.columns["release_at"] = "Published"
    release = runner.ingest(
        "series_observations", [FileInput(path, mapping)], DAY, NOW.date(), "times", NOW
    )
    frame = QuantDataClient(store, release_id=release.release_id).get_dataset("fx_reference_rates")
    assert frame["release_at"].iloc[0] == datetime(2026, 7, 1, 12, 30, tzinfo=UTC)
    assert frame["release_at"].isna().tolist() == [False, True]
    assert frame["observation_date"].tolist() == [DAY, NOW.date()]
    assert frame["observation_time"].isna().all()
    manifest = release.outcomes["wind"].raw_manifests[0]
    records, _ = replay_source(store, manifest, mapping=mapping)
    assert records[0].release_at == frame["release_at"].iloc[0]


@pytest.mark.parametrize("invalid", ["2026-07-01", "2026-07-01T08:30:00", "2026-07-03T00:00:00Z"])
def test_unconfirmed_or_future_release_time_blocks_import(tmp_path: Path, invalid: str) -> None:
    runner = CollectionRunner(MemoryObjectStore(), Settings(), fixture=True)
    path = tmp_path / "invalid.csv"
    path.write_text(
        f"Symbol,Date,Value,Unit,Published\nEURUSD.FX,2026-07-01,1.2,USD_per_EUR,{invalid}\n"
    )
    mapping = wind_mapping()
    mapping.columns["release_at"] = "Published"
    with pytest.raises(IngestionFailed) as failure:
        runner.ingest("series_observations", [FileInput(path, mapping)], DAY, DAY, "bad", NOW)
    assert "release_at" in failure.value.outcomes["wind"].error_message


def test_partial_import_records_failed_source(tmp_path: Path) -> None:
    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(), fixture=True)
    path = tmp_path / "synthetic.csv"
    path.write_text("Symbol,Date,Value,Unit\nEURUSD.FX,2026-07-01,1.2,USD_per_EUR\n")
    wind = FileInput(path, wind_mapping())
    previous = runner.ingest("series_observations", [wind], DAY, DAY, "first", NOW)
    path.write_text("Symbol,Date,Value,Unit\nEURUSD.FX,bad-date,9,USD_per_EUR\n")
    release = runner.ingest(
        "series_observations",
        [wind, ApiInput("ecb", "FX_EURUSD")],
        DAY,
        DAY,
        "mixed",
        NOW + timedelta(hours=1),
    )
    assert release.outcomes["wind"].status == "failed"
    assert release.outcomes["wind"].last_success_at == previous.outcomes["wind"].last_success_at
    assert release.outcomes["wind"].missing_ranges
    assert store.get(release.outcomes["wind"].raw_keys[0]).body == path.read_bytes()
    rows = [row for file in release.files for row in read_records(store, file)]
    assert sorted((row["provider_id"], Decimal(str(row["value"]))) for row in rows) == [
        ("ecb", Decimal("1.175")),
        ("wind", Decimal("1.2")),
    ]


@pytest.mark.parametrize("suffix", ["csv", "parquet"])
def test_repeat_import_and_correction(tmp_path: Path, suffix: str) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings())
    path = tmp_path / f"example.{suffix}"
    wind = FileInput(path, wind_mapping())

    def write(value: str) -> None:
        if suffix == "csv":
            path.write_text(f"Symbol,Date,Value,Unit\nEURUSD.FX,2026-07-01,{value},USD_per_EUR\n")
        else:
            pq.write_table(
                pa.table(
                    {
                        "Symbol": ["EURUSD.FX"],
                        "Date": [DAY],
                        "Value": [value],
                        "Unit": ["USD_per_EUR"],
                    }
                ),
                path,
            )

    write("1.2")
    first = runner.ingest("series_observations", [wind], DAY, DAY, "one", NOW)
    again = runner.ingest("series_observations", [wind], DAY, DAY, "two", NOW + timedelta(days=1))
    assert again.files == first.files
    assert again.release_id == first.release_id
    assert runner.last_report_key.startswith("ops/runs/two/")
    assert store.get(runner.last_report_key).body
    write("1.21")
    corrected = runner.ingest(
        "series_observations", [wind], DAY, DAY, "three", NOW + timedelta(days=2)
    )
    rows = [row for file in corrected.files for row in read_records(store, file)]
    assert [Decimal(str(r["value"])) for r in rows] == [Decimal("1.2"), Decimal("1.21")]


def test_shipped_wind_template_requires_export_permission(tmp_path: Path) -> None:
    mapping = ImportMapping.from_yaml(Path("config/import_mappings/wind.yaml"))
    with pytest.raises(PermissionError):
        import_file(tmp_path / "private.csv", mapping, "one")


def test_export_replays_from_archived_bytes_with_original_mapping(tmp_path: Path) -> None:
    runner = CollectionRunner(MemoryObjectStore(), Settings(), fixture=True)
    path = tmp_path / "data.csv"
    path.write_text("Symbol,Date,Value,Unit\nEURUSD.FX,2026-07-01,1.2,USD_per_EUR\n")
    mapping = wind_mapping()
    release = runner.ingest(
        "series_observations", [FileInput(path, mapping)], DAY, DAY, "capture", NOW
    )
    path.write_text("replaced")
    manifest = release.outcomes["wind"].raw_manifests[0]
    records, missing = replay_source(runner.store, manifest, runner.registry, mapping=mapping)
    assert not missing
    assert (records[0].value, records[0].observed_at) == (Decimal("1.2"), NOW)
    changed = mapping.model_copy(update={"frequency": "monthly"})
    with pytest.raises(ValueError, match="mapping"):
        replay_source(runner.store, manifest, runner.registry, mapping=changed)
    with pytest.raises(PermissionError):
        replay_source(runner.store, manifest, runner.registry)


@pytest.mark.parametrize(
    "broken",
    [
        "UNKNOWN,2026-07-01,1.2,USD_per_EUR",
        "EURUSD.FX,2026-07-01,1.2,EUR_per_USD",
        "EURUSD.FX,2026-07-01T05:00:00+09:00,1.2,USD_per_EUR",
    ],
)
def test_invalid_wind_dimensions_block_every_row(tmp_path: Path, broken: str) -> None:
    runner = CollectionRunner(MemoryObjectStore(), Settings(), fixture=True)
    path = tmp_path / "incompatible.csv"
    path.write_text("Symbol,Date,Value,Unit\nEURUSD.FX,2026-07-01,1.2,USD_per_EUR\n" + broken)
    with pytest.raises(IngestionFailed) as failure:
        runner.ingest(
            "series_observations", [FileInput(path, wind_mapping())], DAY, DAY, "bad", NOW
        )
    assert runner.store.get(failure.value.outcomes["wind"].raw_keys[0]).body == path.read_bytes()
    with pytest.raises(FileNotFoundError):
        runner.catalog.resolve("series_observations")


def test_null_export_value_is_retained_only_in_raw_and_missing_ranges(tmp_path: Path) -> None:
    runner = CollectionRunner(MemoryObjectStore(), Settings(), fixture=True)
    path = tmp_path / "missing.csv"
    path.write_text(
        "Symbol,Date,Value,Unit\nEURUSD.FX,2026-07-01,1.2,USD_per_EUR\n"
        "EURUSD.FX,2026-07-02,,USD_per_EUR\n"
    )
    release = runner.ingest(
        "series_observations",
        [FileInput(path, wind_mapping())],
        DAY,
        DAY + timedelta(days=1),
        "null",
        NOW,
    )
    assert sum(f.row_count for f in release.files) == 1
    assert release.outcomes["wind"].missing_ranges == ["2026-07-02"]
    assert runner.store.get(release.outcomes["wind"].raw_keys[0]).body == path.read_bytes()


def test_identical_wind_data_after_failed_import_publishes_recovered_status(tmp_path: Path) -> None:
    runner = CollectionRunner(MemoryObjectStore(), Settings(), fixture=True)
    path = tmp_path / "recovery.csv"
    contents = "Symbol,Date,Value,Unit\nEURUSD.FX,2026-07-01,1.2,USD_per_EUR\n"
    wind = FileInput(path, wind_mapping())
    path.write_text(contents)
    first = runner.ingest("series_observations", [wind], DAY, DAY, "first", NOW)
    path.write_text("bad")
    with pytest.raises(IngestionFailed):
        runner.ingest("series_observations", [wind], DAY, DAY, "bad", NOW + timedelta(days=1))
    path.write_text(contents)
    recovered = runner.ingest(
        "series_observations", [wind], DAY, DAY, "ok", NOW + timedelta(days=2)
    )
    assert recovered.release_id != first.release_id
    assert recovered.files == first.files


def test_rejected_backfill_cannot_affect_peers_or_hide_its_failure(tmp_path: Path) -> None:
    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(), fixture=True)
    path = tmp_path / "replay.csv"
    path.write_text("Symbol,Date,Value,Unit\nEURUSD.FX,2026-07-01,7.0,USD_per_EUR\n")
    source = FileInput(path, wind_mapping())
    runner.ingest("series_observations", [source], DAY, DAY, "later", NOW + timedelta(days=1))
    release = runner.ingest(
        "series_observations", [ApiInput("ecb", "FX_EURUSD"), source], DAY, DAY, "earlier", NOW
    )
    ecb = read_records(store, release.files[-1])[0]
    assert ecb["quality_status"] == "valid"
    assert not json.loads(ecb["quality_flags"])
    report = json.loads(store.get(release.quality_report["report_key"]).body)
    assert report["wind"]["status"] == "failed"
    assert report["wind"]["run_id"] == "earlier"
    assert release.outcomes["wind"].run_id == "later"


def test_historical_replay_compares_the_preceding_capture(tmp_path: Path) -> None:
    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(), fixture=True)
    path = tmp_path / "replay.csv"
    source = FileInput(path, wind_mapping())
    # Process snapshots out of order. Then the price moves away and returns.
    for offset, value in [(2, "1.20"), (1, "1.10"), (3, "1.20"), (4, "1.30"), (5, "1.20")]:
        path.write_text(f"Symbol,Date,Value,Unit\nEURUSD.FX,2026-07-01,{value},USD_per_EUR\n")
        release = runner.ingest(
            "series_observations", [source], DAY, DAY, str(offset), NOW + timedelta(days=offset)
        )
    rows = sorted(
        (r["ingested_at"], r["value"]) for file in release.files for r in read_records(store, file)
    )
    assert [v for _, v in rows] == [
        Decimal("1.10"),
        Decimal("1.20"),
        Decimal("1.30"),
        Decimal("1.20"),
    ]


def test_late_change_restores_the_next_deduplicated_capture(tmp_path: Path) -> None:
    from quant_data_client import QuantDataClient

    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(), fixture=True)
    path = tmp_path / "overlap.csv"
    for offset, value in [(0, "1.20"), (2, "1.20"), (3, "1.20"), (1, "1.10")]:
        path.write_text(f"Symbol,Date,Value,Unit\nEURUSD.FX,2026-07-01,{value},USD_per_EUR\n")
        release = runner.ingest(
            "series_observations",
            [FileInput(path, wind_mapping())],
            DAY,
            DAY,
            str(offset),
            NOW + timedelta(days=offset),
        )
        if offset == 3:
            runner.catalog.recover(
                "series_observations", release.release_id, expected_release_id=release.release_id
            )
    client = QuantDataClient(store, release_id=release.release_id)
    assert set(release.source_runs) == {"0", "1", "2", "3"}
    for receipt in release.repeated_files:
        report = json.loads(store.get(receipt.report_key).body)
        assert report["wind"]["run_id"] == receipt.source_run
        assert report["wind"]["raw_manifests"]
    for offset, expected in [(0, "1.20"), (1, "1.10"), (2, "1.20"), (3, "1.20")]:
        history = client.get_series_history(
            ["FX_EURUSD"], DAY, DAY, vintage=(NOW + timedelta(days=offset)).date()
        )
        assert Decimal(str(history.iloc[0]["value"])) == Decimal(expected)
    latest = client.get_series_history(["FX_EURUSD"], DAY, DAY)
    assert Decimal(str(latest.iloc[0]["value"])) == Decimal("1.20")
    assert sum(file.row_count for file in release.files) == 3


def test_repeat_between_late_writer_read_and_publish_forces_rebase(tmp_path, monkeypatch):
    store = MemoryObjectStore()
    late = CollectionRunner(store, Settings(), fixture=True)
    repeat = CollectionRunner(store, Settings(), fixture=True)
    path = tmp_path / "first.csv"
    path.write_text("Symbol,Date,Value,Unit\nEURUSD.FX,2026-07-01,1.20,USD_per_EUR\n")
    unchanged = FileInput(path, wind_mapping())
    first = late.ingest("series_observations", [unchanged], DAY, DAY, "first", NOW)
    other = tmp_path / "late.csv"
    other.write_text("Symbol,Date,Value,Unit\nEURUSD.FX,2026-07-01,1.10,USD_per_EUR\n")
    publish = late.catalog.publish
    arrivals = []

    def race(dataset, release, **kwargs):
        if not arrivals:
            arrivals.append(
                repeat.ingest(dataset, [unchanged], DAY, DAY, "repeat", NOW + timedelta(days=2))
            )
        publish(dataset, release, **kwargs)

    monkeypatch.setattr(late.catalog, "publish", race)
    final = late.ingest(
        "series_observations",
        [FileInput(other, wind_mapping())],
        DAY,
        DAY,
        "late",
        NOW + timedelta(days=1),
    )
    assert arrivals[0].release_id == first.release_id
    rows = sorted(
        (r["ingested_at"], r["value"]) for f in final.files for r in read_records(store, f)
    )
    assert [v for _, v in rows] == [Decimal("1.20"), Decimal("1.10"), Decimal("1.20")]
