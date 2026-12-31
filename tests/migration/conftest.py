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
    QualityFlag,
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
        # Most restored databases predate contract admission annotations.
        with repo.transaction() as connection:
            connection.execute(update(provider_symbols).values(transform_json={}))
            if getattr(request, "param", "") == "rates_v1":
                connection.execute(
                    update(provider_symbols)
                    .where(provider_symbols.c.instrument_id == "RATE_US_SOFR")
                    .values(transform_json={"dataset_id": "us_overnight_rates", "version": 1})
                )
            connection.execute(
                update(instruments)
                .where(instruments.c.instrument_id == "EQ_US_SP500")
                .values(unit=None, metadata_json={})
            )
            connection.execute(
                update(provider_symbols)
                .where(
                    provider_symbols.c.instrument_id == "RATE_US_SOFR",
                    provider_symbols.c.provider_id == "fred",
                )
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
        scenario = getattr(request, "param", "")
        sp500 = scenario == "sp500_snapshot"
        symbol = "SP500" if sp500 else "SOFR"
        params = {"series_id": symbol, "file_type": "json"}
        if not sp500 and scenario != "ordinary_fred":
            params.update(realtime_start="1776-07-04", realtime_end="9999-12-31", output_type=1)
        records = [
            SeriesObservation(
                instrument_id="EQ_US_SP500" if sp500 else "RATE_US_SOFR",
                provider_id="fred",
                provider_symbol=symbol,
                observation_date=date(2026, 6, 30),
                value=Decimal(value),
                unit="unknown" if sp500 else "percent",
                frequency="daily",
                available_at=datetime(2026, 7, day, tzinfo=UTC),
                provider_vintage_date=None if sp500 else date(2026, 7, day),
                vintage_source=VintageSource.INGESTION_SNAPSHOT
                if sp500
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
            warning.quality_flags = [
                QualityFlag(rule_id="large_move", severity="warning", message="Fixture warning")
            ]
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

            def save_batch(provider, dataset, body, observations, request_params=None):
                batch_id = uuid4()
                batch = RawResponse(
                    provider_id=provider,
                    dataset=dataset,
                    request_params=request_params or {},
                    fetched_at=fetched_at,
                    content=body,
                    http_status=200,
                )
                stored = LocalRawStore(root).put(batch_id, batch)
                repo.save_payload_manifest(
                    connection,
                    payload_id=batch_id,
                    run_id=run_id,
                    provider_id=provider,
                    dataset=dataset,
                    request_params=batch.request_params,
                    http_status=200,
                    fetched_at=fetched_at,
                    observation_start=None,
                    observation_end=None,
                    parser_version="fixture",
                    stored=stored,
                    record_count=len(observations),
                )
                upsert = (
                    repo.upsert_market_bars
                    if dataset == "candles"
                    else repo.upsert_series_observations
                )
                upsert(connection, payload_id=batch_id, records=observations)
                return stored

            stored = save_batch("fred", "series_observations", b"fixture response", records, params)

            if scenario == "snapshot_midnight":
                connection.execute(text("""
                    UPDATE canonical.series_observations
                    SET provider_vintage_date = NULL, vintage_source = 'ingestion_snapshot',
                        ingested_at = '2026-07-15 23:59:59+00',
                        valid_from = '2026-07-16 00:00:01+00'
                    WHERE version_no = 2
                """))

            def snapshot(instrument, provider, symbol, value):
                return SeriesObservation(
                    instrument_id=instrument,
                    provider_id=provider,
                    provider_symbol=symbol,
                    observation_date=date(2026, 6, 30),
                    value=Decimal(value),
                    unit="percent",
                    frequency="daily",
                    available_at=fetched_at,
                    vintage_source=VintageSource.INGESTION_SNAPSHOT,
                )

            if scenario in {"rates_and_archives", "sixth_key_out_of_order"}:
                save_batch(
                    "us_treasury",
                    "daily_treasury_yield_curve",
                    b"fixture yields",
                    [
                        snapshot(f"RATE_US_TSY_{tenor}", "us_treasury", code, value)
                        for tenor, code, value in [
                            ("3M", "BC_3MONTH", "3.70"),
                            ("2Y", "BC_2YEAR", "3.90"),
                            ("5Y", "BC_5YEAR", "4.10"),
                            ("10Y", "BC_10YEAR", "4.25"),
                            ("30Y", "BC_30YEAR", "4.80"),
                        ]
                    ],
                )
            if scenario == "rates_and_archives":
                # A stale local mapping is evidence to archive, not source admission.
                connection.execute(
                    update(provider_symbols)
                    .where(provider_symbols.c.instrument_id == "EQ_US_SP500")
                    .values(transform_json={"dataset_id": "us_overnight_rates", "version": 1})
                )
                save_batch(
                    "ny_fed",
                    "reference_rates",
                    b"fixture NY Fed",
                    [snapshot("RATE_US_SOFR", "ny_fed", "525", "1.06")],
                )
                # This legacy equity series has no verifiable vintage or approved unit.
                save_batch(
                    "fred",
                    "series_observations",
                    b"fixture index",
                    [
                        records[0].model_copy(
                            update={
                                "instrument_id": "EQ_US_SP500",
                                "provider_symbol": "SP500",
                                "unit": "unknown",
                            }
                        )
                    ],
                    {"series_id": "SP500"},
                )
            if scenario in {"rates_and_archives", "mixed_quality", "bad_bar_reference"}:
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
                provider = "fred" if scenario == "bad_bar_reference" else "coinbase"
                save_batch(provider, "candles", b"fixture candles", bars)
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
