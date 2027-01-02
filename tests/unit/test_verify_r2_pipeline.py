import json
from datetime import date
from decimal import Decimal

import boto3
import pytest
from moto import mock_aws

from asset_data.release.catalog import ReleaseCatalog
from asset_data.settings import Settings
from asset_data.storage.object_store import MemoryObjectStore, S3ObjectStore
from asset_data.storage.parquet import read_records
from scripts.verify_r2_pipeline import main, verify


def test_sample_publication_uses_only_first_available_vintage():
    store = MemoryObjectStore()
    report = verify(store, Settings()).model_dump()
    assert report["counts"] == {"published": 2}
    assert set(report["dataset_releases"]) == {"us_treasury_par_yield_curve", "us_overnight_rates"}
    assert {item["task_key"] for item in report["items"]} == {
        "us_treasury/us_treasury_par_yield_curve/daily_treasury_yield_curve/2026-07-01",
        "fred/us_overnight_rates/SOFR/2026-06-30",
    }
    funding = ReleaseCatalog(store).resolve("us_overnight_rates")
    rows = [row for file in funding.files for row in read_records(store, file)]
    assert [(row["provider_vintage_date"], row["rate_pct"]) for row in rows] == [
        (date(2026, 7, 1), Decimal("3.50"))
    ]
    assert verify(store, Settings()).counts == {"skipped": 2}


def test_offline_verification_never_opens_r2(monkeypatch, capsys):
    def unexpected_store(*args, **kwargs):
        raise AssertionError("Offline verification opened R2")

    monkeypatch.setattr(S3ObjectStore, "from_settings", unexpected_store)
    assert main(["--offline"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["bucket"] is None
    assert report["object_key"] == report["report_key"]


@pytest.fixture
def bucket(monkeypatch):
    bucket = "sample-staging"
    monkeypatch.setenv("ASSET_DATA_R2_BUCKET", bucket)
    monkeypatch.setenv("ASSET_DATA_R2_ENDPOINT_URL", "https://s3.amazonaws.com")
    monkeypatch.setenv("ASSET_DATA_R2_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("ASSET_DATA_R2_SECRET_ACCESS_KEY", "test")
    return bucket


@mock_aws
def test_sample_publication_is_confined_to_its_prefix(bucket, capsys):
    client = boto3.client("s3", region_name="us-east-1")
    client.create_bucket(Bucket=bucket)
    for status in ("published", "skipped"):
        assert main([]) == 0
        report = json.loads(capsys.readouterr().out)
        assert report["bucket"] == bucket
        assert report["object_key"] == "fixtures/schedule/" + report["report_key"]
        stored = client.get_object(Bucket=bucket, Key=report["object_key"])
        assert json.loads(stored["Body"].read())["counts"] == {status: 2}
    objects = client.list_objects_v2(Bucket=bucket)["Contents"]
    assert all(item["Key"].startswith("fixtures/schedule/") for item in objects)


@mock_aws
def test_sample_repair_is_confined_to_the_same_prefix(bucket, monkeypatch, capsys):
    def repair(store, dataset, old, restored):
        assert store.bucket == bucket and store.prefix == "fixtures/schedule"
        assert (dataset, old, restored) == ("us_overnight_rates", "old", "restored")
        return {"fred": 1}

    monkeypatch.setattr("scripts.verify_r2_pipeline.repair_after_rollback", repair)
    assert (
        main(
            [
                "repair",
                "--dataset",
                "us_overnight_rates",
                "--from-release",
                "old",
                "--restored-release",
                "restored",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == {"requeued": {"fred": 1}}
