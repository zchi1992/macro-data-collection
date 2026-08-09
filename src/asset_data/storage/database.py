from __future__ import annotations

import hashlib
import json
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, and_, create_engine, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection

from asset_data.domain import MarketBar, SeriesObservation
from asset_data.storage.raw import StoredPayload
from asset_data.storage.schema import (
    ingestion_items,
    ingestion_runs,
    instruments,
    market_bars,
    payloads,
    provider_symbols,
    providers,
    quality_issues,
    series_observations,
)


def create_db_engine(database_url: str) -> Engine:
    return create_engine(database_url, pool_pre_ping=True)


class Repository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    @contextmanager
    def transaction(self) -> Generator[Connection]:
        with self.engine.begin() as connection:
            yield connection

    def create_run(
        self,
        *,
        run_type: str,
        requested_as_of: datetime,
        trigger: str,
        code_version: str | None = None,
        config_version: str | None = None,
    ) -> UUID:
        run_id = uuid4()
        with self.transaction() as connection:
            connection.execute(
                insert(ingestion_runs).values(
                    run_id=run_id,
                    run_type=run_type,
                    requested_as_of=requested_as_of,
                    trigger=trigger,
                    code_version=code_version,
                    config_version=config_version,
                )
            )
        return run_id

    def finish_run(
        self,
        run_id: UUID,
        *,
        status: str,
        success_count: int,
        failure_count: int,
        manifest: dict[str, Any],
    ) -> None:
        with self.transaction() as connection:
            connection.execute(
                update(ingestion_runs)
                .where(ingestion_runs.c.run_id == run_id)
                .values(
                    finished_at=datetime.now(UTC),
                    status=status,
                    success_count=success_count,
                    failure_count=failure_count,
                    manifest_json=manifest,
                )
            )

    def create_item(
        self,
        run_id: UUID,
        *,
        provider_id: str,
        dataset: str,
        instrument_id: str | None,
        chunk_start: Any = None,
        chunk_end: Any = None,
    ) -> UUID:
        item_id = uuid4()
        with self.transaction() as connection:
            connection.execute(
                insert(ingestion_items).values(
                    item_id=item_id,
                    run_id=run_id,
                    provider_id=provider_id,
                    dataset=dataset,
                    instrument_id=instrument_id,
                    chunk_start=chunk_start,
                    chunk_end=chunk_end,
                )
            )
        return item_id

    def finish_item(self, item_id: UUID, **values: Any) -> None:
        values["finished_at"] = datetime.now(UTC)
        with self.transaction() as connection:
            connection.execute(
                update(ingestion_items).where(ingestion_items.c.item_id == item_id).values(**values)
            )

    def advisory_lock(self, connection: Connection, lock_key: str) -> None:
        digest = hashlib.sha256(lock_key.encode("utf-8")).digest()
        signed_key = int.from_bytes(digest[:8], byteorder="big", signed=True)
        connection.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": signed_key},
        )

    def save_payload_manifest(
        self,
        connection: Connection,
        *,
        payload_id: UUID,
        run_id: UUID,
        provider_id: str,
        dataset: str,
        request_params: dict[str, Any],
        http_status: int,
        fetched_at: datetime,
        observation_start: Any,
        observation_end: Any,
        stored: StoredPayload,
        record_count: int,
        parser_version: str,
        status: str = "stored",
        error_message: str | None = None,
    ) -> None:
        fingerprint = hashlib.sha256(
            json.dumps(request_params, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        connection.execute(
            insert(payloads).values(
                payload_id=payload_id,
                run_id=run_id,
                provider_id=provider_id,
                dataset=dataset,
                request_fingerprint=fingerprint,
                request_params_json=request_params,
                http_status=http_status,
                fetched_at=fetched_at,
                observation_start=observation_start,
                observation_end=observation_end,
                storage_uri=stored.storage_uri,
                sha256=stored.sha256,
                record_count=record_count,
                parser_version=parser_version,
                status=status,
                error_message=error_message,
            )
        )

    def upsert_market_bars(
        self,
        connection: Connection,
        *,
        payload_id: UUID,
        records: Sequence[MarketBar],
    ) -> tuple[int, int]:
        inserted = updated = 0
        for record in records:
            key = and_(
                market_bars.c.instrument_id == record.instrument_id,
                market_bars.c.provider_id == record.provider_id,
                market_bars.c.interval == record.interval,
                market_bars.c.session_date == record.session_date,
                market_bars.c.price_type == record.price_type,
                market_bars.c.adjustment_type.is_not_distinct_from(record.adjustment_type),
                market_bars.c.is_current.is_(True),
            )
            current = (
                connection.execute(
                    select(
                        market_bars.c.market_bar_id,
                        market_bars.c.record_hash,
                        market_bars.c.version_no,
                    )
                    .where(key)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            record_hash = record.record_hash()
            if current and current["record_hash"] == record_hash:
                continue
            now = datetime.now(UTC)
            version_no = 1
            if current:
                version_no = int(current["version_no"]) + 1
                connection.execute(
                    update(market_bars)
                    .where(market_bars.c.market_bar_id == current["market_bar_id"])
                    .values(is_current=False, valid_to=now)
                )
                updated += 1
            values = record.model_dump(mode="python", exclude={"quality_flags"})
            values.update(
                market_bar_id=uuid4(),
                raw_payload_id=payload_id,
                quality_status=record.quality_status.value,
                quality_flags_json=[flag.model_dump(mode="json") for flag in record.quality_flags],
                record_hash=record_hash,
                version_no=version_no,
                valid_from=now,
                is_current=True,
            )
            connection.execute(insert(market_bars).values(**values))
            inserted += 1
        return inserted, updated

    def upsert_series_observations(
        self,
        connection: Connection,
        *,
        payload_id: UUID,
        records: Sequence[SeriesObservation],
    ) -> tuple[int, int]:
        inserted = updated = 0
        for record in records:
            key = and_(
                series_observations.c.instrument_id == record.instrument_id,
                series_observations.c.provider_id == record.provider_id,
                series_observations.c.observation_date == record.observation_date,
                series_observations.c.is_current.is_(True),
            )
            current = (
                connection.execute(
                    select(
                        series_observations.c.series_observation_id,
                        series_observations.c.record_hash,
                        series_observations.c.version_no,
                    )
                    .where(key)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            record_hash = record.record_hash()
            if current and current["record_hash"] == record_hash:
                continue
            now = datetime.now(UTC)
            version_no = 1
            if current:
                version_no = int(current["version_no"]) + 1
                connection.execute(
                    update(series_observations)
                    .where(
                        series_observations.c.series_observation_id
                        == current["series_observation_id"]
                    )
                    .values(is_current=False, valid_to=now)
                )
                updated += 1
            values = record.model_dump(mode="python", exclude={"quality_flags"})
            values["vintage_source"] = record.vintage_source.value
            values.update(
                series_observation_id=uuid4(),
                raw_payload_id=payload_id,
                quality_status=record.quality_status.value,
                quality_flags_json=[flag.model_dump(mode="json") for flag in record.quality_flags],
                record_hash=record_hash,
                version_no=version_no,
                valid_from=now,
                is_current=True,
            )
            connection.execute(insert(series_observations).values(**values))
            inserted += 1
        return inserted, updated

    def record_quality_issues(
        self,
        connection: Connection,
        *,
        run_id: UUID,
        item_id: UUID | None,
        instrument_id: str,
        provider_id: str,
        issues: Sequence[Any],
    ) -> None:
        if not issues:
            return
        connection.execute(
            insert(quality_issues),
            [
                {
                    "issue_id": uuid4(),
                    "run_id": run_id,
                    "item_id": item_id,
                    "instrument_id": instrument_id,
                    "provider_id": provider_id,
                    "rule_id": issue.rule_id,
                    "severity": issue.severity,
                    "message": issue.message,
                    "context_json": issue.context,
                }
                for issue in issues
            ],
        )

    def current_other_series_values(
        self,
        connection: Connection,
        *,
        instrument_id: str,
        provider_id: str,
        observation_date: Any,
    ) -> list[tuple[str, Decimal]]:
        rows = connection.execute(
            select(
                series_observations.c.provider_id,
                series_observations.c.value,
            ).where(
                series_observations.c.instrument_id == instrument_id,
                series_observations.c.provider_id != provider_id,
                series_observations.c.observation_date == observation_date,
                series_observations.c.is_current.is_(True),
                series_observations.c.quality_status.in_(["valid", "warning"]),
            )
        ).all()
        return [(str(row.provider_id), Decimal(str(row.value))) for row in rows]

    def sync_registry(
        self,
        provider_rows: Sequence[dict[str, Any]],
        instrument_rows: Sequence[dict[str, Any]],
        mapping_rows: Sequence[dict[str, Any]],
    ) -> None:
        with self.transaction() as connection:
            for row in provider_rows:
                statement = pg_insert(providers).values(**row)
                connection.execute(
                    statement.on_conflict_do_update(
                        index_elements=[providers.c.provider_id],
                        set_={
                            key: getattr(statement.excluded, key)
                            for key in row
                            if key != "provider_id"
                        }
                        | {"updated_at": datetime.now(UTC)},
                    )
                )
            for row in instrument_rows:
                statement = pg_insert(instruments).values(**row)
                connection.execute(
                    statement.on_conflict_do_update(
                        index_elements=[instruments.c.instrument_id],
                        set_={
                            key: getattr(statement.excluded, key)
                            for key in row
                            if key != "instrument_id"
                        }
                        | {"updated_at": datetime.now(UTC)},
                    )
                )
            for row in mapping_rows:
                existing = connection.execute(
                    select(provider_symbols.c.provider_symbol_id).where(
                        provider_symbols.c.instrument_id == row["instrument_id"],
                        provider_symbols.c.provider_id == row["provider_id"],
                        provider_symbols.c.provider_symbol == row["provider_symbol"],
                        provider_symbols.c.valid_from.is_not_distinct_from(row.get("valid_from")),
                    )
                ).scalar_one_or_none()
                if existing:
                    connection.execute(
                        update(provider_symbols)
                        .where(provider_symbols.c.provider_symbol_id == existing)
                        .values(**row)
                    )
                else:
                    connection.execute(insert(provider_symbols).values(**row))

    def get_run(self, run_id: UUID) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(select(ingestion_runs).where(ingestion_runs.c.run_id == run_id))
                .mappings()
                .one_or_none()
            )
            return dict(row) if row else None

    def failed_items(self, run_id: UUID) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            rows = connection.execute(
                select(ingestion_items).where(
                    ingestion_items.c.run_id == run_id,
                    ingestion_items.c.status == "failed",
                )
            ).mappings()
            return [dict(row) for row in rows]

    def quality_issues_for_run(self, run_id: UUID) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            rows = connection.execute(
                select(quality_issues).where(quality_issues.c.run_id == run_id)
            ).mappings()
            return [dict(row) for row in rows]
