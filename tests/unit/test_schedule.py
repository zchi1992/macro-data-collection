from datetime import UTC, datetime

from asset_data.orchestration.schedule import due_groups


def test_market_due_window_changes_with_dst() -> None:
    # 2026-07-01 normal close is 20:00 UTC; trigger is 21:00 UTC.
    assert due_groups(datetime(2026, 7, 1, 21, 30, tzinfo=UTC)).market
    # 2026-01-05 normal close is 21:00 UTC; trigger is 22:00 UTC.
    assert due_groups(datetime(2026, 1, 5, 22, 30, tzinfo=UTC)).market


def test_crypto_due_on_weekend() -> None:
    due = due_groups(datetime(2026, 7, 4, 0, 30, tzinfo=UTC))
    assert due.crypto
