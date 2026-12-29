"""Session dates and exchange closing times independent of collection schedules."""

from datetime import date, datetime, timedelta
from functools import lru_cache

import exchange_calendars as xcals
import pandas_market_calendars as mcal
from dateutil.easter import easter

DAY = timedelta(days=1)


@lru_cache(maxsize=32)
def _government_sessions(year: int) -> frozenset[date]:
    sessions = mcal.get_calendar("SIFMA_US").valid_days(f"{year}-01-01", f"{year}-12-31")
    return frozenset(stamp.date() for stamp in sessions)


def is_session(calendar: str, day: date) -> bool:
    if calendar == "24/7":
        return True
    if calendar == "24/5":
        return day.weekday() < 5
    if calendar == "SIFMA_US":
        return day in _government_sessions(day.year)
    if calendar == "TARGET":
        holidays = {(1, 1), (5, 1), (12, 25), (12, 26)}
        sunday = easter(day.year)
        return (
            day.weekday() < 5
            and (day.month, day.day) not in holidays
            and day not in {sunday - 2 * DAY, sunday + DAY}
        )
    return xcals.get_calendar(calendar).is_session(day)


def shift_session(calendar: str, day: date, count: int) -> date:
    """Move by signed sessions, leaving the supplied date unchanged for zero."""
    direction = DAY if count > 0 else -DAY
    for _ in range(abs(count)):
        day += direction
        while not is_session(calendar, day):
            day += direction
    return day


def session_close(calendar: str, day: date) -> datetime:
    """Return the exchange's UTC close, including shortened sessions."""
    return xcals.get_calendar(calendar).session_close(day).to_pydatetime()
