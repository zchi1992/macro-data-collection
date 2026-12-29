import os
from datetime import UTC, date, datetime
from decimal import Decimal
from importlib import import_module
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text, update
from sqlalchemy.engine import make_url

from asset_data.domain import (
    MarketBar,
    QualityStatus,
    RawResponse,
    SeriesObservation,
    VintageSource,
)
from asset_data.registry.loader import load_registry, registry_rows
from asset_data.storage.database import Repository
from asset_data.storage.raw import LocalRawStore
from asset_data.storage.schema import instruments, provider_symbols


@pytest.fixture(scope="session")
def postgres_admin():
    configured = os.getenv("MIGRATION_TEST_ADMIN_URL") or os.getenv("ASSET_DATA_DATABASE_URL")
    if configured:
        yield configured
        return
    docker = pytest.importorskip("docker")
    try:
        docker.from_env().ping()
    except docker.errors.DockerException:
        pytest.skip("PostgreSQL migration tests require a disposable PostgreSQL server")
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("postgres:18-alpine", driver="psycopg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture(scope="session")
def legacy_snapshot(postgres_admin, tmp_path_factory, request):
    admin = create_engine(postgres_admin, isolation_level="AUTOCOMMIT")
    database = f"migration_test_{uuid4().hex}"
    url = make_url(postgres_admin).set(database=database)
    engine = create_engine(url)
    with admin.connect() as connection:
        connection.exec_driver_sql(f'CREATE DATABASE "{database}"')
    try:
        config = Config("alembic.ini")
        config.set_main_option("sqlalchemy.url", url.render_as_string(hide_password=False))
        with pytest.MonkeyPatch.context() as patch:
            patch.delenv("ASSET_DATA_DATABASE_URL", raising=False)
            command.upgrade(config, "head")
        repo = Repository(engine)
        repo.sync_registry(*registry_rows(load_registry(Path("config"))))
        # Restored pre-migration databases have no v1 contract admission annotations.
        with repo.transaction() as connection:
            connection.execute(update(provider_symbols).values(transform_json={}))
            connection.execute(
                update(instruments)
                .where(instruments.c.instrument_id == "EQ_US_SP500")
                .values(unit=None, metadata_json={})
            )
            connection.execute(
                update(provider_symbols)
                .where(provider_symbols.c.instrument_id == "CREDIT_US_IG_OAS")
                .values(priority=9)
            )
        fetched_at = datetime(2026, 7, 15, tzinfo=UTC)
        run_id = repo.create_run(run_type="test", requested_as_of=fetched_at, trigger="pytest")
        with repo.transaction() as connection:
            connection.execute(
                text(
                    "UPDATE ops.ingestion_runs SET manifest_json = CAST(:body AS jsonb) "
                    "WHERE run_id = :run_id"
                ),
                {"body": '{"numeric":1.12345678901234567890123456789}', "run_id": run_id},
            )
        root = tmp_path_factory.mktemp("restored-raw")
        payload_id = uuid4()
        scenario = getattr(request, "param", "")
        sp500 = scenario in {"ordinary_fred", "sp500_snapshot"}
        snapshot = scenario == "sp500_snapshot"
        symbol = "SP500" if sp500 else "BAMLC0A0CM"
        params = {"series_id": symbol, "file_type": "json"}
        if not sp500:
            params.update(realtime_start="1776-07-04", realtime_end="9999-12-31", output_type=1)
        raw = RawResponse(
            provider_id="fred",
            dataset="series_observations",
            request_params=params,
            fetched_at=fetched_at,
            content=b"fixture response",
            http_status=200,
        )
        stored = LocalRawStore(root).put(payload_id, raw)
        records = [
            SeriesObservation(
                instrument_id="EQ_US_SP500" if sp500 else "CREDIT_US_IG_OAS",
                provider_id="fred",
                provider_symbol=symbol,
                observation_date=date(2026, 6, 30),
                value=Decimal(value),
                unit="unknown" if sp500 else "percent",
                frequency="daily",
                available_at=datetime(2026, 7, day, tzinfo=UTC),
                provider_vintage_date=None if snapshot else date(2026, 7, day),
                vintage_source=VintageSource.INGESTION_SNAPSHOT
                if snapshot
                else VintageSource.PROVIDER,
            )
            for day, value in [(1, "1.00"), (15, "1.05")]
        ]
        if scenario == "out_of_order":
            records.reverse()
        if scenario in {"mixed_quality", "warning_current"}:
            first, latest = records
            warning = latest if scenario == "warning_current" else first
            warning.quality_status = QualityStatus.WARNING
            records = [
                first,
                first.model_copy(
                    update={
                        "quality_status": QualityStatus.QUARANTINED,
                        "value": Decimal("99"),
                        "unit": "unrecognized",
                    }
                ),
                latest,
                first.model_copy(
                    update={
                        "quality_status": QualityStatus.MISSING,
                        "observation_date": date(2026, 6, 1),
                    }
                ),
            ]
        if scenario == "all_unusable":
            records[0].quality_status = QualityStatus.STALE
            records[1].quality_status = QualityStatus.UNAVAILABLE
        if scenario == "quarantined_current":
            records[1].quality_status = QualityStatus.QUARANTINED
        if scenario == "sixth_key_out_of_order":
            records = [
                record.model_copy(update={"observation_date": date(2026, 6, observation_day)})
                for observation_day in range(1, 7)
                for record in (reversed(records) if observation_day == 6 else records)
            ]
        with repo.transaction() as connection:
            repo.save_payload_manifest(
                connection,
                payload_id=payload_id,
                run_id=run_id,
                provider_id="fred",
                dataset=raw.dataset,
                request_params=params,
                http_status=200,
                fetched_at=fetched_at,
                observation_start=None,
                observation_end=None,
                stored=stored,
                record_count=len(records),
                parser_version="fixture",
            )
            repo.upsert_series_observations(connection, payload_id=payload_id, records=records)
            if scenario in {"sixth_key_out_of_order", "mixed_quality"}:
                candles_id = uuid4()
                candles = raw.model_copy(
                    update={
                        "provider_id": "coinbase",
                        "dataset": "candles",
                        "content": b"fixture candles",
                    }
                )
                repo.save_payload_manifest(
                    connection,
                    payload_id=candles_id,
                    run_id=run_id,
                    provider_id="coinbase",
                    dataset="candles",
                    request_params={},
                    http_status=200,
                    fetched_at=fetched_at,
                    observation_start=None,
                    observation_end=None,
                    parser_version="fixture",
                    stored=LocalRawStore(root).put(candles_id, candles),
                    record_count=2,
                )
                bars = [
                    MarketBar(
                        instrument_id="CRYPTO_BTCUSD",
                        provider_id="coinbase",
                        provider_symbol="BTC-USD",
                        bar_time_utc=fetched_at,
                        session_date=fetched_at.date(),
                        currency="USD",
                        price_type="spot",
                        open=Decimal(10),
                        high=Decimal(11),
                        low=Decimal(9),
                        close=Decimal(10),
                        volume=Decimal(volume),
                    )
                    for volume in [7, 9]
                ]
                if scenario == "mixed_quality":
                    bars[0].quality_status = QualityStatus.QUARANTINED
                repo.upsert_market_bars(connection, payload_id=candles_id, records=bars)
        yield (
            engine,
            root,
            f"raw/fred/series_observations/ingest_date=2026-07-15/{run_id}/{stored.sha256}",
        )
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.exec_driver_sql(f'DROP DATABASE "{database}"')
        admin.dispose()


@pytest.fixture
def migration(monkeypatch):
    monkeypatch.syspath_prepend(str(Path.cwd()))
    return import_module("scripts.migrate_postgres_to_r2")


@pytest.fixture
def staging(monkeypatch):
    import boto3
    from moto import mock_aws

    from asset_data.settings import Settings
    from asset_data.storage.object_store import S3ObjectStore

    with mock_aws():
        bucket = "migration-fixture"
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=bucket)
        monkeypatch.setenv("ASSET_DATA_R2_BUCKET", bucket)
        monkeypatch.setenv("ASSET_DATA_R2_ENDPOINT_URL", "https://s3.amazonaws.com")
        monkeypatch.setenv("ASSET_DATA_R2_ACCESS_KEY_ID", "fixture")
        monkeypatch.setenv("ASSET_DATA_R2_SECRET_ACCESS_KEY", "fixture")
        yield s3, bucket, S3ObjectStore.from_settings(Settings(), prefix="staging/fixture")
