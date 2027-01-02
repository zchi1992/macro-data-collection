from datetime import UTC, date, datetime

from asset_data.utils.calendars import is_session, session_close, shift_session


def test_target_session_offsets_skip_the_easter_closure() -> None:
    thursday = date(2026, 4, 2)
    tuesday = date(2026, 4, 7)
    assert shift_session("TARGET", thursday, 1) == tuesday
    assert shift_session("TARGET", tuesday, -1) == thursday


def test_weekend_availability_depends_on_calendar() -> None:
    saturday = date(2026, 7, 4)
    assert is_session("24/7", saturday)
    assert not is_session("24/5", saturday)


def test_exchange_close_uses_shortened_session_before_applying_any_delay() -> None:
    close = session_close("XNYS", date(2026, 11, 27))
    assert close == datetime(2026, 11, 27, 18, tzinfo=UTC)
