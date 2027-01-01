"""Wall clock for recording when data actually arrived."""

from datetime import UTC, datetime


def utc_now() -> datetime:
    return datetime.now(UTC)
