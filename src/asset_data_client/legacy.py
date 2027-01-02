from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, time
from typing import Any

import pandas as pd
from sqlalchemy import Engine, bindparam, create_engine, text


class PostgresDataClient:
    """Read-only client that queries only the read_api schema."""

    def __init__(self, database_url: str | None = None, *, engine: Engine | None = None) -> None:
        if engine is None and database_url is None:
            raise ValueError("database_url or engine is required")
        self.engine = engine or create_engine(str(database_url), pool_pre_ping=True)

    def list_instruments(
        self,
        *,
        asset_class: str | None = None,
        availability_status: str | None = None,
        enabled_only: bool = True,
    ) -> pd.DataFrame:
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if asset_class:
            clauses.append("asset_class = :asset_class")
            params["asset_class"] = asset_class
        if availability_status:
            clauses.append("availability_status = :availability_status")
            params["availability_status"] = availability_status
        if enabled_only:
            clauses.append("enabled")
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        return self._read(f"SELECT * FROM read_api.v_instruments{where}", params)

    def get_market_history(
        self,
        instrument_ids: Sequence[str],
        start: date,
        end: date,
    ) -> pd.DataFrame:
        return self._read_expanding(
            """
            SELECT * FROM read_api.v_market_daily
            WHERE instrument_id IN :instrument_ids
              AND session_date BETWEEN :start AND :end
            ORDER BY instrument_id, session_date
            """,
            {"instrument_ids": list(instrument_ids), "start": start, "end": end},
        )

    def get_latest_market(self, instrument_ids: Sequence[str] | None = None) -> pd.DataFrame:
        if instrument_ids is None:
            return self._read("SELECT * FROM read_api.v_latest_market ORDER BY instrument_id", {})
        return self._read_expanding(
            """
            SELECT * FROM read_api.v_latest_market
            WHERE instrument_id IN :instrument_ids
            ORDER BY instrument_id
            """,
            {"instrument_ids": list(instrument_ids)},
        )

    def get_series_history(
        self,
        instrument_ids: Sequence[str],
        start: date,
        end: date,
        vintage: date | None = None,
    ) -> pd.DataFrame:
        if vintage is None:
            return self._read_expanding(
                """
                SELECT * FROM read_api.v_series_history
                WHERE instrument_id IN :instrument_ids
                  AND observation_date BETWEEN :start AND :end
                ORDER BY instrument_id, observation_date
                """,
                {"instrument_ids": list(instrument_ids), "start": start, "end": end},
            )
        cutoff = datetime.combine(vintage, time.max, tzinfo=UTC)
        return self._read_expanding(
            """
            WITH eligible AS (
                SELECT *,
                       row_number() OVER (
                           PARTITION BY instrument_id, observation_date
                           ORDER BY provider_priority,
                                    CASE quality_status
                                      WHEN 'valid' THEN 0 WHEN 'warning' THEN 1 ELSE 2
                                    END,
                                    provider_vintage_date DESC NULLS LAST,
                                    valid_from DESC
                       ) AS vintage_rank
                FROM read_api.v_series_versions
                WHERE instrument_id IN :instrument_ids
                  AND observation_date BETWEEN :start AND :end
                  AND available_at <= :cutoff
                  AND (
                    (vintage_source = 'provider' AND provider_vintage_date <= :vintage)
                    OR
                    (vintage_source <> 'provider' AND valid_from <= :cutoff)
                  )
            )
            SELECT * FROM eligible
            WHERE vintage_rank = 1
            ORDER BY instrument_id, observation_date
            """,
            {
                "instrument_ids": list(instrument_ids),
                "start": start,
                "end": end,
                "vintage": vintage,
                "cutoff": cutoff,
            },
        )

    def get_series_revisions(self, instrument_id: str, observation_date: date) -> pd.DataFrame:
        return self._read(
            """
            SELECT * FROM read_api.v_series_versions
            WHERE instrument_id = :instrument_id
              AND observation_date = :observation_date
            ORDER BY provider_priority, provider_vintage_date, version_no
            """,
            {"instrument_id": instrument_id, "observation_date": observation_date},
        )

    def get_latest_series(self, instrument_ids: Sequence[str] | None = None) -> pd.DataFrame:
        if instrument_ids is None:
            return self._read("SELECT * FROM read_api.v_latest_series ORDER BY instrument_id", {})
        return self._read_expanding(
            """
            SELECT * FROM read_api.v_latest_series
            WHERE instrument_id IN :instrument_ids
            ORDER BY instrument_id
            """,
            {"instrument_ids": list(instrument_ids)},
        )

    def get_freshness(self, instrument_ids: Sequence[str] | None = None) -> pd.DataFrame:
        if instrument_ids is None:
            return self._read("SELECT * FROM read_api.v_data_freshness ORDER BY instrument_id", {})
        return self._read_expanding(
            """
            SELECT * FROM read_api.v_data_freshness
            WHERE instrument_id IN :instrument_ids
            ORDER BY instrument_id
            """,
            {"instrument_ids": list(instrument_ids)},
        )

    def _read(self, query: str, params: dict[str, Any]) -> pd.DataFrame:
        with self.engine.connect() as connection:
            return pd.read_sql_query(text(query), connection, params=params)

    def _read_expanding(self, query: str, params: dict[str, Any]) -> pd.DataFrame:
        statement = text(query).bindparams(bindparam("instrument_ids", expanding=True))
        with self.engine.connect() as connection:
            return pd.read_sql_query(statement, connection, params=params)
