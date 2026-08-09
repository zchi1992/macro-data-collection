from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from asset_data.domain import MarketBar, SeriesObservation, VintageSource


def test_market_hash_ignores_observation_timestamp() -> None:
    common = {
        "instrument_id": "CRYPTO_BTCUSD",
        "provider_id": "coinbase",
        "provider_symbol": "BTC-USD",
        "session_date": date(2026, 7, 1),
        "bar_time_utc": datetime(2026, 7, 1, tzinfo=UTC),
        "close": Decimal("100"),
    }
    first = MarketBar(**common, observed_at=datetime(2026, 7, 2, tzinfo=UTC))
    second = MarketBar(**common, observed_at=datetime(2026, 7, 3, tzinfo=UTC))
    assert first.record_hash() == second.record_hash()


def test_series_requires_timezone_aware_available_at() -> None:
    with pytest.raises(ValidationError):
        SeriesObservation(
            instrument_id="RATE_US_SOFR",
            provider_id="ny_fed",
            provider_symbol="525",
            observation_date=date(2026, 7, 1),
            value=Decimal("3.68"),
            unit="percent",
            frequency="daily",
            available_at=datetime(2026, 7, 2),
            vintage_source=VintageSource.INGESTION_SNAPSHOT,
        )
