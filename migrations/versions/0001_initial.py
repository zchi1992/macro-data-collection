"""Initial cross-asset platform schemas, tables, views, and reader grants.

Revision ID: 0001
Revises:
Create Date: 2026-07-30
"""

from alembic import op
from sqlalchemy import text

from asset_data.storage.schema import metadata

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


VIEW_SQL = """
CREATE OR REPLACE VIEW read_api.v_instruments AS
SELECT
    i.*,
    ps.provider_id AS default_provider_id,
    ps.provider_symbol AS default_provider_symbol,
    ps.dataset AS default_dataset
FROM metadata.instruments i
LEFT JOIN LATERAL (
    SELECT provider_id, provider_symbol, dataset
    FROM metadata.provider_symbols p
    WHERE p.instrument_id = i.instrument_id AND p.enabled
    ORDER BY p.priority, p.provider_id
    LIMIT 1
) ps ON true;

CREATE OR REPLACE VIEW read_api.v_market_daily AS
WITH ranked AS (
    SELECT
        b.*,
        p.name AS provider,
        COALESCE(ps.priority, 2147483647) AS provider_priority,
        row_number() OVER (
            PARTITION BY b.instrument_id, b.session_date, b.interval,
                         b.price_type, b.adjustment_type
            ORDER BY COALESCE(ps.priority, 2147483647),
                     CASE b.quality_status WHEN 'valid' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,
                     b.ingested_at DESC
        ) AS source_rank
    FROM canonical.market_bars b
    JOIN metadata.providers p USING (provider_id)
    LEFT JOIN LATERAL (
        SELECT priority
        FROM metadata.provider_symbols mapping
        WHERE mapping.instrument_id = b.instrument_id
          AND mapping.provider_id = b.provider_id
          AND mapping.provider_symbol = b.provider_symbol
          AND mapping.enabled
          AND (mapping.valid_from IS NULL OR mapping.valid_from <= b.session_date)
          AND (mapping.valid_to IS NULL OR mapping.valid_to >= b.session_date)
        ORDER BY mapping.priority
        LIMIT 1
    ) ps ON true
    WHERE b.is_current
      AND b.quality_status NOT IN ('quarantined', 'missing', 'unavailable')
)
SELECT * FROM ranked WHERE source_rank = 1;

CREATE OR REPLACE VIEW read_api.v_latest_market AS
SELECT *
FROM (
    SELECT m.*, row_number() OVER (
        PARTITION BY instrument_id ORDER BY session_date DESC, ingested_at DESC
    ) AS latest_rank
    FROM read_api.v_market_daily m
) ranked
WHERE latest_rank = 1;

CREATE OR REPLACE VIEW read_api.v_series_history AS
WITH ranked AS (
    SELECT
        s.*,
        p.name AS provider,
        COALESCE(ps.priority, 2147483647) AS provider_priority,
        row_number() OVER (
            PARTITION BY s.instrument_id, s.observation_date
            ORDER BY COALESCE(ps.priority, 2147483647),
                     CASE s.quality_status WHEN 'valid' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,
                     s.ingested_at DESC
        ) AS source_rank
    FROM canonical.series_observations s
    JOIN metadata.providers p USING (provider_id)
    LEFT JOIN LATERAL (
        SELECT priority
        FROM metadata.provider_symbols mapping
        WHERE mapping.instrument_id = s.instrument_id
          AND mapping.provider_id = s.provider_id
          AND mapping.provider_symbol = s.provider_symbol
          AND mapping.enabled
          AND (mapping.valid_from IS NULL OR mapping.valid_from <= s.observation_date)
          AND (mapping.valid_to IS NULL OR mapping.valid_to >= s.observation_date)
        ORDER BY mapping.priority
        LIMIT 1
    ) ps ON true
    WHERE s.is_current
      AND s.quality_status NOT IN ('quarantined', 'missing', 'unavailable')
)
SELECT * FROM ranked WHERE source_rank = 1;

CREATE OR REPLACE VIEW read_api.v_series_versions AS
SELECT s.*, p.name AS provider, COALESCE(ps.priority, 2147483647) AS provider_priority
FROM canonical.series_observations s
JOIN metadata.providers p USING (provider_id)
LEFT JOIN LATERAL (
    SELECT priority
    FROM metadata.provider_symbols mapping
    WHERE mapping.instrument_id = s.instrument_id
      AND mapping.provider_id = s.provider_id
      AND mapping.provider_symbol = s.provider_symbol
      AND mapping.enabled
      AND (mapping.valid_from IS NULL OR mapping.valid_from <= s.observation_date)
      AND (mapping.valid_to IS NULL OR mapping.valid_to >= s.observation_date)
    ORDER BY mapping.priority
    LIMIT 1
) ps ON true
WHERE s.quality_status NOT IN ('quarantined', 'missing', 'unavailable');

CREATE OR REPLACE VIEW read_api.v_latest_series AS
SELECT *
FROM (
    SELECT s.*, row_number() OVER (
        PARTITION BY instrument_id ORDER BY observation_date DESC, ingested_at DESC
    ) AS latest_rank
    FROM read_api.v_series_history s
) ranked
WHERE latest_rank = 1;

CREATE OR REPLACE VIEW read_api.v_data_freshness AS
SELECT
    i.instrument_id,
    i.asset_class,
    i.frequency,
    GREATEST(m.latest_date, s.latest_date) AS latest_observation_date,
    GREATEST(m.latest_ingested_at, s.latest_ingested_at) AS latest_ingested_at,
    CASE
      WHEN i.availability_status = 'unavailable' THEN 'unavailable'
      WHEN GREATEST(m.latest_date, s.latest_date) IS NULL THEN 'missing'
      WHEN CURRENT_DATE - GREATEST(m.latest_date, s.latest_date) >
           COALESCE(
             (i.metadata_json->>'freshness_max_calendar_days')::integer,
             CASE WHEN i.asset_class = 'crypto' THEN 2 ELSE 5 END
           ) THEN 'stale'
      ELSE 'valid'
    END AS freshness_status
FROM metadata.instruments i
LEFT JOIN (
    SELECT instrument_id, max(session_date) AS latest_date,
           max(ingested_at) AS latest_ingested_at
    FROM read_api.v_market_daily GROUP BY instrument_id
) m USING (instrument_id)
LEFT JOIN (
    SELECT instrument_id, max(observation_date) AS latest_date,
           max(ingested_at) AS latest_ingested_at
    FROM read_api.v_series_history GROUP BY instrument_id
) s USING (instrument_id);
"""


def upgrade() -> None:
    connection = op.get_bind()
    for schema in ("metadata", "raw", "canonical", "ops", "read_api"):
        connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
    metadata.create_all(connection)
    connection.execute(text(VIEW_SQL))
    connection.execute(
        text(
            """
            DO $$
            BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'asset_data_reader') THEN
                    CREATE ROLE asset_data_reader NOLOGIN;
                END IF;
            END
            $$;
            GRANT USAGE ON SCHEMA read_api TO asset_data_reader;
            GRANT SELECT ON ALL TABLES IN SCHEMA read_api TO asset_data_reader;
            ALTER DEFAULT PRIVILEGES IN SCHEMA read_api
                GRANT SELECT ON TABLES TO asset_data_reader;
            """
        )
    )


def downgrade() -> None:
    connection = op.get_bind()
    for schema in ("read_api", "canonical", "raw", "ops", "metadata"):
        connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
