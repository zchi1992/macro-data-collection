import json
import os
import subprocess
import sys
from decimal import Decimal

import pytest

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("legacy_snapshot", ["mixed_quality"], indirect=True)
def test_only_eligible_versions_enter_standard_files(migration, legacy_snapshot, staging):
    from asset_data.release.catalog import ReleaseCatalog
    from asset_data.storage.parquet import read_records

    engine, root, _ = legacy_snapshot
    _, _, store = staging
    report = migration.migrate(engine, root, store)
    assert report.exit_code == 0, (
        report.discrepancies,
        [q for q in report.samples if not q["match"]],
    )
    archive = report.tables["canonical.series_observations"]
    assert archive["verified_rows"] == archive["count"] == 4
    rows = [
        json.loads(line)
        for chunk in archive["objects"]
        for line in store.get(chunk["key"]).body.splitlines()
    ]
    assert sorted(
        (row["version_no"], row["quality_status"], row["is_current"]) for row in rows
    ) == [
        (1, "missing", True),
        (1, "warning", False),
        (2, "quarantined", False),
        (3, "valid", True),
    ]
    series = report.datasets["us_overnight_rates"]
    assert series["versions"] == 4
    assert series["business_keys"] == 2
    assert series["eligible_versions"] == series["staged_versions"] == 2
    assert series["eligible_business_keys"] == series["staged_business_keys"] == 1
    assert report.tables["canonical.market_bars"]["verified_rows"] == 2
    assert report.tables["canonical.market_bars"]["out_of_scope_versions"] == 2
    assert list(report.releases) == ["us_overnight_rates"]
    release = ReleaseCatalog(store).resolve("us_overnight_rates")
    standard = [row for part in release.files for row in read_records(store, part)]
    assert [row["quality_flags"] for row in standard] == [["large_move"], []]
    assert series["versions_by_key"] == {"sql_rows": 2, "staged_rows": 2, "mismatches": 0}
    assert series["current"] == {"sql_rows": 1, "staged_rows": 1, "mismatches": 0}
    sample = next(q for q in report.samples if q["kind"] == "revisions")
    assert sorted((v["version_no"], v["value"]) for v in sample["expected"]) == [
        (1, "1"),
        (2, "1.05"),
    ]
    assert all(q["match"] for q in report.samples)
    assert migration.migrate(engine, root, store, verify_only=True) == report


@pytest.mark.parametrize("legacy_snapshot", ["all_unusable"], indirect=True)
def test_empty_eligible_history_verifies_archive_without_publication(
    migration, legacy_snapshot, staging
):
    engine, root, _ = legacy_snapshot
    s3, bucket, store = staging
    report = migration.migrate(engine, root, store)
    assert report.exit_code == 0, report.discrepancies
    assert not report.releases
    assert not report.samples
    assert s3.list_objects_v2(Bucket=bucket, Prefix="staging/fixture/standard/")["KeyCount"] == 0
    with pytest.raises(FileNotFoundError):
        store.get("catalog/us_overnight_rates/latest.json")
    stats = report.datasets["us_overnight_rates"]
    assert stats["versions"] == 2
    assert stats["eligible_versions"] == stats["staged_versions"] == 0
    assert (
        stats["versions_by_key"]
        == stats["current"]
        == {
            "sql_rows": 0,
            "staged_rows": 0,
            "mismatches": 0,
        }
    )
    assert migration.migrate(engine, root, store, verify_only=True) == report
    archive = report.tables["canonical.series_observations"]
    assert archive["verified_rows"] == 2
    store.put(archive["objects"][0]["key"], b"changed")
    failed = migration.migrate(engine, root, store, verify_only=True)
    assert failed.exit_code != 0
    assert failed.tables["canonical.series_observations"]["verified_rows"] == 0


def test_export_preserves_all_versions_registry_and_audit(migration, legacy_snapshot, staging):
    engine, root, raw_key = legacy_snapshot
    _, _, store = staging
    report = migration.migrate(engine, root, store)
    assert report.exit_code == 0
    assert set(report.tables) == {
        "canonical.market_bars",
        "canonical.series_observations",
        "raw.payloads",
        "metadata.providers",
        "metadata.instruments",
        "metadata.provider_symbols",
        "ops.ingestion_runs",
        "ops.ingestion_items",
        "ops.quality_issues",
    }
    assert report.tables["metadata.instruments"]["count"] == 58
    assert report.tables["canonical.series_observations"]["count"] == 2
    assert report.datasets["us_overnight_rates"]["business_keys"] == 1
    assert report.datasets["us_overnight_rates"]["versions"] == 2
    assert report.datasets["us_overnight_rates"]["staged_business_keys"] == 1
    assert report.datasets["us_overnight_rates"]["staged_versions"] == 2
    assert store.get(raw_key).body == b"fixture response"
    run_chunk = report.tables["ops.ingestion_runs"]["objects"][0]["key"]
    archived_run = json.loads(store.get(run_chunk).body, parse_float=Decimal)
    assert archived_run["manifest_json"]["numeric"] == Decimal("1.12345678901234567890123456789")
    assert {q["kind"] for q in report.samples} >= {"current", "revisions", "point_in_time"}
    assert all(q["match"] for q in report.samples)
    assert {
        q["expected"][0]["value"]
        for q in report.samples
        if q["kind"] == "point_in_time" and q["expected"]
    } == {"1", "1.05"}
    assert migration.migrate(engine, root, store, verify_only=True).exit_code == 0
    assert migration.migrate(engine, root, store).releases == report.releases


def test_cli_dry_run_needs_no_r2_credentials(legacy_snapshot):
    engine, root, _ = legacy_snapshot
    result = subprocess.run(
        [
            sys.executable,
            "scripts/migrate_postgres_to_r2.py",
            "--dry-run",
            "--raw-root",
            str(root),
            "--staging-prefix",
            "staging/rehearsal",
        ],
        env={k: v for k, v in os.environ.items() if "_R2_" not in k}
        | {
            "ASSET_DATA_DATABASE_URL": engine.url.render_as_string(hide_password=False),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["raw_object_count"] == 1


@pytest.mark.parametrize("legacy_snapshot", ["unannotated", "rates_v1"], indirect=True)
def test_pinned_registry_adds_admission_without_changing_legacy_priority(
    migration, legacy_snapshot, staging
):
    from asset_data.registry.loader import Registry
    from asset_data.release.catalog import ReleaseCatalog

    engine, root, _ = legacy_snapshot
    _, _, store = staging
    report = migration.migrate(engine, root, store)
    assert report.exit_code == 0
    release = ReleaseCatalog(store).resolve(
        "us_overnight_rates", report.releases["us_overnight_rates"]
    )
    assert release.contract_snapshot.dataset_id == "us_overnight_rates"
    assert release.contract_snapshot.version == release.contract_version
    registry = Registry.model_validate_json(store.get(release.registry_key).body)
    mapping = registry.mapping_for("RATE_US_SOFR", "fred")
    assert mapping.priority == 9
    assert mapping.transform_json["version"] == 2
    assert mapping.transform_json["dataset_id"] == "us_overnight_rates"
    assert mapping.transform_json["fields"] == {"observation_date": "date", "rate_pct": "value"}
    assert mapping.transform_json["units"] == {"rate_pct": "percent"}


@pytest.mark.parametrize("legacy_snapshot", ["sp500_snapshot"], indirect=True)
def test_non_rates_only_snapshot_is_archived_without_standard_files(
    migration, legacy_snapshot, staging
):
    engine, root, raw_key = legacy_snapshot
    s3, bucket, store = staging
    report = migration.migrate(engine, root, store)
    assert report.exit_code == 0, report.discrepancies
    assert not report.releases
    assert not report.samples
    assert s3.list_objects_v2(Bucket=bucket, Prefix="staging/fixture/standard/")["KeyCount"] == 0
    archive = report.tables["canonical.series_observations"]
    assert archive["out_of_scope_versions"] == archive["verified_rows"] == 2
    chunk = archive["objects"][0]["key"]
    assert all(json.loads(line)["unit"] == "unknown" for line in store.get(chunk).body.splitlines())
    assert store.get(raw_key).body == b"fixture response"
    assert migration.migrate(engine, root, store, verify_only=True) == report


@pytest.mark.parametrize("legacy_snapshot", ["rates_and_archives"], indirect=True)
def test_rates_reconcile_independently_while_other_assets_remain_archived(
    migration, legacy_snapshot, staging
):
    from asset_data.release.catalog import ReleaseCatalog
    from asset_data.storage.parquet import read_source_records
    from quant_data_client import QuantDataClient

    engine, root, _ = legacy_snapshot
    s3, bucket, store = staging
    report = migration.migrate(engine, root, store)
    assert report.exit_code == 0, report.discrepancies
    assert report.raw_object_count == report.tables["raw.payloads"]["verified_rows"] == 5
    assert report.tables["canonical.series_observations"]["verified_rows"] == 9
    assert report.tables["canonical.series_observations"]["out_of_scope_versions"] == 1
    assert report.tables["canonical.market_bars"]["verified_rows"] == 2
    assert report.tables["canonical.market_bars"]["out_of_scope_versions"] == 2
    curve = "us_treasury_par_yield_curve"
    funding = "us_overnight_rates"
    assert set(report.datasets) == set(report.releases) == {curve, funding}
    assert report.releases[curve] != report.releases[funding]
    client = QuantDataClient(store, release_id=report.releases[funding])
    assert client.list_instruments()["instrument_id"].tolist() == ["RATE_US_SOFR"]
    archived = report.tables["metadata.provider_symbols"]["objects"]
    archived_mapping = next(
        row
        for chunk in archived
        for row in map(json.loads, store.get(chunk["key"]).body.splitlines())
        if row["instrument_id"] == "EQ_US_SP500"
    )
    assert archived_mapping["transform_json"] == {"dataset_id": funding, "version": 1}
    objects = s3.list_objects_v2(Bucket=bucket, Prefix="staging/fixture/standard/")["Contents"]
    assert {obj["Key"].split("/")[3] for obj in objects} == {curve, funding}

    def rows(name):
        release = ReleaseCatalog(store).resolve(name)
        assert release.contract_snapshot.dataset_id == name
        return [row for part in release.files for row in read_source_records(store, part)]

    assert {row["tenor"]: row["yield_pct"] for row in rows(curve)} == {
        "3M": Decimal("3.70"),
        "2Y": Decimal("3.90"),
        "5Y": Decimal("4.10"),
        "10Y": Decimal("4.25"),
        "30Y": Decimal("4.80"),
    }
    assert sorted((row["provider"], row["rate_pct"]) for row in rows(funding)) == [
        ("fred", Decimal("1.00")),
        ("fred", Decimal("1.05")),
        ("ny_fed", Decimal("1.06")),
    ]
    for name, versions, current in [(curve, 5, 5), (funding, 3, 1)]:
        assert report.datasets[name]["versions_by_key"] == {
            "sql_rows": versions,
            "staged_rows": versions,
            "mismatches": 0,
        }
        assert report.datasets[name]["current"] == {
            "sql_rows": current,
            "staged_rows": current,
            "mismatches": 0,
        }
    assert all(sample["match"] for sample in report.samples)
    sample = next(q for q in report.samples if q["dataset"] == funding and q["kind"] == "current")
    assert sample["actual"][0]["provider_id"] == "ny_fed"
    assert migration.migrate(engine, root, store) == report
    assert migration.migrate(engine, root, store, verify_only=True) == report
