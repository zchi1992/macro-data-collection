import os
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text

from asset_data.domain import SeriesObservation, VintageSource
from asset_data.registry.loader import load_registry, registry_rows
from asset_data.storage.database import Repository
from asset_data.storage.raw import StoredPayload
from asset_data.storage.schema import series_observations
from asset_data_client import AssetDataClient

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def database_url():
    configured = os.environ.get("ASSET_DATA_DATABASE_URL")
    if configured:
        yield configured
        return
    docker = pytest.importorskip("docker")
    try:
        docker.from_env().ping()
    except Exception as error:
        pytest.skip(f"Docker is not available: {error}")
    testcontainers = pytest.importorskip("testcontainers.postgres")
    with testcontainers.PostgresContainer("postgres:18-alpine") as postgres:
        yield postgres.get_connection_url().replace("psycopg2", "psycopg")


@pytest.fixture(scope="module")
def repository(database_url):
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")
    repo = Repository(create_engine(database_url))
    registry = load_registry(Path("config"))
    repo.sync_registry(*registry_rows(registry))
    return repo


def test_migration_creates_views_and_reader_role(repository: Repository) -> None:
    with repository.engine.connect() as connection:
        assert (
            connection.execute(text("SELECT to_regclass('read_api.v_series_history')")).scalar_one()
            == "read_api.v_series_history"
        )
        assert (
            connection.execute(text("SELECT count(*) FROM metadata.instruments")).scalar_one() == 58
        )
        assert connection.execute(
            text("SELECT has_schema_privilege('asset_data_reader', 'read_api', 'USAGE')")
        ).scalar_one()
        assert not connection.execute(
            text("SELECT has_schema_privilege('asset_data_reader', 'canonical', 'USAGE')")
        ).scalar_one()


def test_series_upsert_is_idempotent_and_versioned(repository: Repository) -> None:
    run_id = repository.create_run(
        run_type="test",
        requested_as_of=datetime.now(UTC),
        trigger="pytest",
    )
    payload_id = uuid4()
    base = SeriesObservation(
        instrument_id="RATE_US_SOFR",
        provider_id="ny_fed",
        provider_symbol="525",
        observation_date=date(2026, 7, 1),
        value=Decimal("3.68"),
        unit="percent",
        frequency="daily",
        available_at=datetime(2026, 7, 2, tzinfo=UTC),
        vintage_source=VintageSource.INGESTION_SNAPSHOT,
    )
    with repository.transaction() as connection:
        repository.save_payload_manifest(
            connection,
            payload_id=payload_id,
            run_id=run_id,
            provider_id="ny_fed",
            dataset="reference_rates",
            request_params={},
            http_status=200,
            fetched_at=datetime.now(UTC),
            observation_start=date(2026, 7, 1),
            observation_end=date(2026, 7, 1),
            stored=StoredPayload("file:///tmp/test.gz", "0" * 64, 1),
            record_count=1,
            parser_version="test",
        )
        assert repository.upsert_series_observations(
            connection, payload_id=payload_id, records=[base]
        ) == (1, 0)
        assert repository.upsert_series_observations(
            connection, payload_id=payload_id, records=[base]
        ) == (0, 0)
    revised_payload_id = uuid4()
    revised = base.model_copy(update={"value": Decimal("3.69")})
    with repository.transaction() as connection:
        repository.save_payload_manifest(
            connection,
            payload_id=revised_payload_id,
            run_id=run_id,
            provider_id="ny_fed",
            dataset="reference_rates",
            request_params={"revision": True},
            http_status=200,
            fetched_at=datetime.now(UTC),
            observation_start=date(2026, 7, 1),
            observation_end=date(2026, 7, 1),
            stored=StoredPayload("file:///tmp/test2.gz", "1" * 64, 1),
            record_count=1,
            parser_version="test",
        )
        assert repository.upsert_series_observations(
            connection, payload_id=revised_payload_id, records=[revised]
        ) == (1, 1)
    with repository.engine.connect() as connection:
        rows = connection.execute(
            select(
                series_observations.c.version_no,
                series_observations.c.is_current,
                series_observations.c.value,
            ).where(series_observations.c.instrument_id == "RATE_US_SOFR")
        ).all()
    assert len(rows) == 2
    assert sum(bool(row.is_current) for row in rows) == 1
    assert max(row.version_no for row in rows) == 2


def test_provider_vintage_query_returns_as_known_value(repository: Repository) -> None:
    run_id = repository.create_run(
        run_type="test",
        requested_as_of=datetime.now(UTC),
        trigger="pytest",
    )
    payload_id = uuid4()
    first = SeriesObservation(
        instrument_id="CREDIT_US_IG_OAS",
        provider_id="fred",
        provider_symbol="BAMLC0A0CM",
        observation_date=date(2026, 6, 30),
        value=Decimal("1.00"),
        unit="percent",
        frequency="daily",
        available_at=datetime(2026, 7, 1, tzinfo=UTC),
        provider_vintage_date=date(2026, 7, 1),
        vintage_source=VintageSource.PROVIDER,
    )
    second = first.model_copy(
        update={
            "value": Decimal("1.05"),
            "available_at": datetime(2026, 7, 15, tzinfo=UTC),
            "provider_vintage_date": date(2026, 7, 15),
        }
    )
    with repository.transaction() as connection:
        repository.save_payload_manifest(
            connection,
            payload_id=payload_id,
            run_id=run_id,
            provider_id="fred",
            dataset="series_observations",
            request_params={"vintage_test": True},
            http_status=200,
            fetched_at=datetime.now(UTC),
            observation_start=date(2026, 6, 30),
            observation_end=date(2026, 6, 30),
            stored=StoredPayload("file:///tmp/vintage.gz", "2" * 64, 1),
            record_count=2,
            parser_version="test",
        )
        repository.upsert_series_observations(
            connection,
            payload_id=payload_id,
            records=[first, second],
        )
    client = AssetDataClient(engine=repository.engine)
    as_known = client.get_series_history(
        ["CREDIT_US_IG_OAS"],
        date(2026, 6, 30),
        date(2026, 6, 30),
        vintage=date(2026, 7, 10),
    )
    current = client.get_series_history(
        ["CREDIT_US_IG_OAS"],
        date(2026, 6, 30),
        date(2026, 6, 30),
    )
    assert Decimal(str(as_known.iloc[0]["value"])) == Decimal("1.00")
    assert Decimal(str(current.iloc[0]["value"])) == Decimal("1.05")
