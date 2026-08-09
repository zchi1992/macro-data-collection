from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

import exchange_calendars as xcals


@dataclass(frozen=True)
class DueGroups:
    market: bool
    crypto: bool


def due_groups(now: datetime) -> DueGroups:
    """Return groups in their configured collection windows.

    Market collection remains due for six hours after the NYSE close-plus-delay
    window. Crypto remains due for one hour after its UTC cutoff-plus-delay.
    Repeated invocations are safe because canonical writes are idempotent.
    """

    now_utc = now.astimezone(UTC)
    calendar = xcals.get_calendar("XNYS")
    session = calendar.date_to_session(now_utc.date(), direction="previous")
    close = calendar.session_close(session).to_pydatetime().astimezone(UTC)
    market_trigger = close + timedelta(minutes=60)
    market_due = market_trigger <= now_utc <= market_trigger + timedelta(hours=6)

    crypto_trigger = datetime.combine(now_utc.date(), time(0, 15), tzinfo=UTC)
    crypto_due = crypto_trigger <= now_utc <= crypto_trigger + timedelta(hours=1)
    return DueGroups(market=market_due, crypto=crypto_due)
