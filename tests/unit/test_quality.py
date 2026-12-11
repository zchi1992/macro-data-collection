from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from asset_data.domain import MarketBar, QualityStatus, SeriesObservation, VintageSource
from asset_data.quality import QualityEngine, load_quality_rules


def _engine() -> QualityEngine:
    return QualityEngine(load_quality_rules(Path("config/quality_rules.yaml")))


def test_invalid_ohlc_is_quarantined() -> None:
    record = MarketBar(
        instrument_id="CRYPTO_BTCUSD",
        provider_id="coinbase",
        provider_symbol="BTC-USD",
        session_date=date(2026, 7, 1),
        bar_time_utc=datetime(2026, 7, 1, tzinfo=UTC),
        open=Decimal("100"),
        high=Decimal("90"),
        low=Decimal("80"),
        close=Decimal("95"),
    )
    issues = _engine().evaluate_market([record], asset_class="crypto")
    assert any(issue.rule_id == "ohlc_consistency" for issue in issues)
    assert record.quality_status == QualityStatus.QUARANTINED


def test_out_of_range_rate_is_warning() -> None:
    record = SeriesObservation(
        instrument_id="RATE_US_SOFR",
        provider_id="ny_fed",
        provider_symbol="525",
        observation_date=date(2026, 7, 1),
        value=Decimal("120"),
        unit="percent",
        frequency="daily",
        available_at=datetime(2026, 7, 2, tzinfo=UTC),
        vintage_source=VintageSource.INGESTION_SNAPSHOT,
    )
    issues = _engine().evaluate_series([record], asset_class="rate")
    assert any(issue.rule_id == "rate_range" for issue in issues)
    assert record.quality_status == QualityStatus.WARNING


def test_crypto_gap_and_jump_are_flagged() -> None:
    first = MarketBar(
        instrument_id="CRYPTO_BTCUSD",
        provider_id="coinbase",
        provider_symbol="BTC-USD",
        session_date=date(2026, 7, 1),
        bar_time_utc=datetime(2026, 7, 1, tzinfo=UTC),
        close=Decimal("100"),
    )
    second = MarketBar(
        instrument_id="CRYPTO_BTCUSD",
        provider_id="coinbase",
        provider_symbol="BTC-USD",
        session_date=date(2026, 7, 3),
        bar_time_utc=datetime(2026, 7, 3, tzinfo=UTC),
        close=Decimal("200"),
    )
    issues = _engine().evaluate_market([first, second], asset_class="crypto")
    assert {issue.rule_id for issue in issues} >= {
        "abnormal_daily_jump",
        "missing_crypto_day",
    }
    assert second.quality_status == QualityStatus.WARNING


def test_cross_source_deviation_is_warning() -> None:
    record = SeriesObservation(
        instrument_id="RATE_US_SOFR",
        provider_id="fred",
        provider_symbol="SOFR",
        observation_date=date(2026, 7, 1),
        value=Decimal("4.00"),
        unit="percent",
        frequency="daily",
        available_at=datetime(2026, 7, 2, tzinfo=UTC),
        vintage_source=VintageSource.INGESTION_SNAPSHOT,
    )
    flag = _engine().evaluate_cross_source(
        record,
        asset_class="rate",
        other_provider="ny_fed",
        other_value=Decimal("3.60"),
    )
    assert flag is not None
    assert flag.rule_id == "cross_source_deviation"
    assert record.quality_status == QualityStatus.WARNING


def test_conflicting_values_within_an_official_vintage_are_quarantined() -> None:
    observation = SeriesObservation(
        instrument_id="RATE_US_SOFR",
        provider_id="fred",
        provider_symbol="SOFR",
        observation_date=date(2026, 6, 30),
        value=Decimal("3.50"),
        unit="percent",
        frequency="daily",
        available_at=datetime(2026, 7, 1, tzinfo=UTC),
        provider_vintage_date=date(2026, 7, 1),
        vintage_source=VintageSource.PROVIDER,
    )
    conflict = observation.model_copy(update={"value": Decimal("3.58")}, deep=True)
    later = observation.model_copy(update={"provider_vintage_date": date(2026, 7, 15)}, deep=True)
    _engine().evaluate_series([observation, conflict, later], asset_class="rate")
    assert [r.quality_status for r in [observation, conflict, later]] == [
        QualityStatus.QUARANTINED,
        QualityStatus.QUARANTINED,
        QualityStatus.VALID,
    ]
