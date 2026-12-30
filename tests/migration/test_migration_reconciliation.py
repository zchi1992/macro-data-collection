import pytest

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("legacy_snapshot", ["snapshot_midnight"], indirect=True)
def test_snapshot_crossing_midnight_cannot_be_published_early(migration, legacy_snapshot):
    engine, root, _ = legacy_snapshot
    report = migration.migrate(engine, root, None)
    assert any("visibility date" in message for message in report.discrepancies)
    assert not report.releases


@pytest.mark.parametrize("legacy_snapshot", ["warning_current"], indirect=True)
def test_quality_filter_keeps_point_in_time_disagreements_blocking(
    migration, legacy_snapshot, staging
):
    engine, root, _ = legacy_snapshot
    _, _, store = staging
    report = migration.migrate(engine, root, store)
    assert report.exit_code != 0
    failed = [sample for sample in report.samples if not sample["match"]]
    assert [sample["kind"] for sample in failed] == ["point_in_time"]
    assert failed[0]["expected"][0]["quality_status"] == "valid"
    assert failed[0]["actual"][0]["quality_status"] == "warning"
    with pytest.raises(FileNotFoundError):
        store.get("catalog/us_overnight_rates/latest.json")


@pytest.mark.parametrize("legacy_snapshot", ["quarantined_current"], indirect=True)
def test_resurrecting_an_older_value_blocks_staging(migration, legacy_snapshot, staging):
    engine, root, _ = legacy_snapshot
    _, _, store = staging
    report = migration.migrate(engine, root, store)
    assert report.exit_code != 0
    stats = report.datasets["us_overnight_rates"]
    assert stats["staged_versions"] == 1
    assert stats["current"] == {"sql_rows": 0, "staged_rows": 1, "mismatches": 1}
    with pytest.raises(FileNotFoundError):
        store.get("catalog/us_overnight_rates/latest.json")


@pytest.mark.parametrize("legacy_snapshot", ["sixth_key_out_of_order"], indirect=True)
def test_unsampled_current_and_revision_drift_blocks_staging(migration, legacy_snapshot, staging):
    engine, root, _ = legacy_snapshot
    _, _, store = staging
    report = migration.migrate(engine, root, store)
    assert report.exit_code != 0
    stats = report.datasets["us_overnight_rates"]
    assert stats["versions"] == stats["staged_versions"] == 12
    assert stats["business_keys"] == stats["staged_business_keys"] == 6
    assert all(sample["match"] and sample["day"] != "2026-06-06" for sample in report.samples)
    assert stats["current"]["mismatches"] == 1
    assert stats["versions_by_key"]["mismatches"] == 2
    curve = report.datasets["us_treasury_par_yield_curve"]
    assert curve["versions_by_key"] == {"sql_rows": 5, "staged_rows": 5, "mismatches": 0}
    assert curve["current"] == {"sql_rows": 5, "staged_rows": 5, "mismatches": 0}
    with pytest.raises(FileNotFoundError):
        store.get("catalog/us_treasury_par_yield_curve/latest.json")
    assert any("2026-06-06" in detail for detail in report.discrepancies)
    with pytest.raises(FileNotFoundError):
        store.get("catalog/us_overnight_rates/latest.json")


@pytest.mark.parametrize("legacy_snapshot", ["out_of_order"], indirect=True)
def test_different_current_values_block_staging_pointer(migration, legacy_snapshot, staging):
    engine, root, _ = legacy_snapshot
    _, _, store = staging
    report = migration.migrate(engine, root, store)
    assert report.exit_code != 0
    assert any(q["kind"] == "current" and not q["match"] for q in report.samples)
    with pytest.raises(FileNotFoundError):
        store.get("catalog/us_overnight_rates/latest.json")


@pytest.mark.parametrize("legacy_snapshot", ["ordinary_fred"], indirect=True)
def test_ordinary_fred_request_cannot_prove_official_sofr_vintage(
    migration, legacy_snapshot, staging
):
    engine, root, raw_key = legacy_snapshot
    _, _, store = staging
    report = migration.migrate(engine, root, store)
    assert report.exit_code != 0
    assert any("ALFRED" in message and "SOFR" in message for message in report.discrepancies)
    assert not report.releases
    assert store.get(raw_key).body == b"fixture response"


def test_missing_raw_object_blocks_cutover(migration, legacy_snapshot, staging):
    engine, root, missing_key = legacy_snapshot
    s3, bucket, store = staging
    production = "catalog/us_overnight_rates/latest.json"
    s3.put_object(Bucket=bucket, Key=production, Body=b"previous release")
    assert migration.migrate(engine, root, store).exit_code == 0
    s3.delete_object(Bucket=bucket, Key=f"staging/fixture/{missing_key}")
    report = migration.migrate(engine, root, store, verify_only=True)
    assert report.missing_references == [missing_key]
    assert report.exit_code != 0
    assert s3.get_object(Bucket=bucket, Key=production)["Body"].read() == b"previous release"


def test_dry_run_detects_missing_local_archive(migration, legacy_snapshot, tmp_path):
    engine, _, missing_key = legacy_snapshot
    report = migration.migrate(engine, tmp_path, None)
    assert report.missing_references == [missing_key]
    assert report.exit_code != 0


def test_cli_rejects_production_prefix(migration, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "sys.argv",
        ["migrate", "--raw-root", str(tmp_path), "--staging-prefix", "catalog/us_overnight_rates"],
    )
    with pytest.raises(SystemExit) as exc:
        migration.main()
    assert exc.value.code != 0


def test_unprefixed_s3_store_is_rejected_before_export(migration, legacy_snapshot, staging):
    from asset_data.storage.object_store import S3ObjectStore

    engine, root, _ = legacy_snapshot
    s3, bucket, _ = staging
    with pytest.raises(ValueError, match="staging"):
        migration.migrate(engine, root, S3ObjectStore(s3, bucket))
    assert s3.list_objects_v2(Bucket=bucket)["KeyCount"] == 0


def test_corrupt_local_raw_is_not_published(migration, legacy_snapshot, staging, tmp_path):
    import gzip
    from shutil import copytree

    engine, root, raw_key = legacy_snapshot
    s3, bucket, store = staging
    restored = copytree(root, tmp_path / "raw")
    archive = next(restored.rglob("*.gz"))
    archive.write_bytes(gzip.compress(b"changed after snapshot"))
    report = migration.migrate(engine, restored, store)
    assert report.exit_code != 0
    assert any(raw_key in item for item in report.discrepancies)
    assert (
        s3.list_objects_v2(Bucket=bucket, Prefix="staging/fixture/catalog/us_overnight_rates/")[
            "KeyCount"
        ]
        == 0
    )


@pytest.mark.parametrize("legacy_snapshot", ["bad_bar_reference"], indirect=True)
def test_wrong_archive_only_raw_source_blocks_rates_publication(
    migration, legacy_snapshot, staging
):
    engine, root, _ = legacy_snapshot
    _, _, store = staging
    report = migration.migrate(engine, root, store)
    assert report.exit_code != 0
    assert any("Raw source mismatch" in message for message in report.discrepancies)
    assert not report.releases
