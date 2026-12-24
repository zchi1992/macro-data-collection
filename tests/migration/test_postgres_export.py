import json
import os
import subprocess
import sys
from decimal import Decimal

import pytest

pytestmark = pytest.mark.integration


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
    assert report.datasets["series_observations"]["business_keys"] == 1
    assert report.datasets["series_observations"]["versions"] == 2
    assert report.datasets["series_observations"]["staged_business_keys"] == 1
    assert report.datasets["series_observations"]["staged_versions"] == 2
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


def test_pinned_registry_adds_admission_without_changing_legacy_priority(
    migration, legacy_snapshot, staging
):
    from asset_data.registry.loader import Registry
    from asset_data.storage.catalog import ReleaseCatalog

    engine, root, _ = legacy_snapshot
    _, _, store = staging
    report = migration.migrate(engine, root, store)
    release = ReleaseCatalog(store).resolve(
        "series_observations", report.releases["series_observations"]
    )
    registry = Registry.model_validate_json(store.get(release.registry_key).body)
    mapping = registry.mapping_for("CREDIT_US_IG_OAS", "fred")
    assert mapping.priority == 9
    assert mapping.transform_json["contract_id"] == "series_observations"


@pytest.mark.parametrize("legacy_snapshot", ["sp500_snapshot"], indirect=True)
def test_sp500_historical_unit_conversion_preserves_lossless_archive(
    migration, legacy_snapshot, staging
):
    from asset_data.storage.catalog import ReleaseCatalog
    from asset_data.storage.parquet import read_records

    engine, root, _ = legacy_snapshot
    _, _, store = staging
    report = migration.migrate(engine, root, store)
    assert report.exit_code == 0
    assert report.conversions == {"fred_sp500_unknown_to_index_points": 2}
    release = ReleaseCatalog(store).resolve("series_observations")
    rows = read_records(store, release.files[0])
    assert [row["unit"] for row in rows] == ["index_points", "index_points"]
    chunk = report.tables["canonical.series_observations"]["objects"][0]["key"]
    assert all(json.loads(line)["unit"] == "unknown" for line in store.get(chunk).body.splitlines())
