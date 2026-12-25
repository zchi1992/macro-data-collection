"""Plan daily publication targets using an explicit clock and persisted stream state."""

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas_market_calendars as mcal
from dateutil.easter import easter
from pydantic import BaseModel, ConfigDict, Field, PositiveInt

DAY = timedelta(days=1)
Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]+$")]
JobStatus = Literal["due", "waiting", "skipped", "retry"]


class DatasetSchedule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_id: Identifier
    dataset_id: Identifier
    instrument_id: Identifier
    timezone: str = "UTC"
    calendar: str = "24/7"
    earliest_check: time = time(0)
    delay_after_close_minutes: Annotated[int, Field(ge=0)] | None = None
    target_lag_days: Annotated[int, Field(ge=0, le=7)] = 0
    release_lag_sessions: Annotated[int, Field(ge=0, le=7)] = 0
    poll_minutes: PositiveInt = 30
    retry_delays_minutes: Annotated[tuple[PositiveInt, ...], Field(min_length=1)] = (30, 60, 120)
    release_window_minutes: PositiveInt = 360
    deadline_minutes: PositiveInt = 360
    lookback_days: Annotated[int, Field(ge=0, le=366)] = 7
    catchup_limit: Annotated[int, Field(ge=1, le=366)] = 7

    @property
    def key(self) -> str:
        return f"{self.provider_id}/{self.dataset_id}/{self.instrument_id}"


class Attempt(BaseModel):
    status: Literal["running", "failed", "published", "replay"]
    count: PositiveInt
    last_attempt: datetime
    next_retry: datetime | None = None
    release_id: str | None = None


class StreamState(BaseModel):
    checkpoint: date | None = None
    periods: dict[date, Attempt] = Field(default_factory=dict[date, Attempt])


class ScheduleState(BaseModel):
    streams: dict[str, StreamState] = Field(default_factory=dict)


class PlannedJob(BaseModel):
    provider_id: str
    dataset_id: str
    instrument_id: str
    target_period: date
    start: date
    task_key: str
    status: JobStatus
    reason: str


class SchedulePlan(BaseModel):
    due: list[PlannedJob] = Field(default_factory=list[PlannedJob])
    waiting: list[PlannedJob] = Field(default_factory=list[PlannedJob])
    skipped: list[PlannedJob] = Field(default_factory=list[PlannedJob])
    retry: list[PlannedJob] = Field(default_factory=list[PlannedJob])

    @property
    def jobs(self) -> list[PlannedJob]:
        return self.due + self.retry + self.waiting + self.skipped


@lru_cache(maxsize=32)
def _government_sessions(year: int) -> frozenset[date]:
    sessions = mcal.get_calendar("SIFMA_US").valid_days(f"{year}-01-01", f"{year}-12-31")
    return frozenset(stamp.date() for stamp in sessions)


def _is_session(calendar: str, day: date) -> bool:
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


def _shift_session(schedule: DatasetSchedule, day: date, count: int) -> date:
    direction = DAY if count > 0 else -DAY
    for _ in range(abs(count)):
        day += direction
        while not _is_session(schedule.calendar, day):
            day += direction
    return day


def _trigger(schedule: DatasetSchedule, day: date) -> datetime:
    if schedule.delay_after_close_minutes is not None:
        close = xcals.get_calendar(schedule.calendar).session_close(day).to_pydatetime()
        return close + timedelta(minutes=schedule.delay_after_close_minutes)
    return datetime.combine(day, schedule.earliest_check, tzinfo=ZoneInfo(schedule.timezone))


def in_release_window(now: datetime, schedule: DatasetSchedule) -> bool:
    local_day = now.astimezone(ZoneInfo(schedule.timezone)).date()
    for day in (local_day, local_day - DAY):
        if _is_session(schedule.calendar, day):
            trigger = _trigger(schedule, day)
            if trigger <= now <= trigger + timedelta(minutes=schedule.release_window_minutes):
                return True
    return False


def _targets(schedule: DatasetSchedule, latest: date, stream: StreamState) -> list[date]:
    # Continue a long outage from the oldest unseen date across successive wakeups.
    replay = sorted(
        period
        for period, item in stream.periods.items()
        if item.status == "replay" and period <= latest
    )
    if replay:
        return replay[: schedule.catchup_limit]
    seen = max(stream.periods, default=stream.checkpoint)
    if stream.checkpoint and seen:
        seen = max(seen, stream.checkpoint)
    pending = {period for period, item in stream.periods.items() if item.status != "published"}
    if seen is None or latest <= seen:
        pending.add(latest)
    else:
        day = seen + DAY
        added = 0
        while day <= latest and added < schedule.catchup_limit:
            if _is_session(schedule.calendar, day) or day == latest:
                pending.add(day)
                added += 1
            day += DAY
    return sorted(pending)


def _status(
    schedule: DatasetSchedule,
    period: date,
    now: datetime,
    stream: StreamState,
) -> tuple[JobStatus, str]:
    attempt = stream.periods.get(period)
    if attempt and attempt.status == "replay":
        return "due", "task lost from rolled-back release"
    if (attempt and attempt.status == "published") or (
        attempt is None and stream.checkpoint and period <= stream.checkpoint
    ):
        return "skipped", "release already checkpointed"
    if not _is_session(schedule.calendar, period):
        return "skipped", "calendar closed"
    release_day = _shift_session(schedule, period, schedule.release_lag_sessions)
    release_day += timedelta(days=schedule.target_lag_days)
    trigger = _trigger(schedule, release_day)
    if now < trigger:
        return "waiting", "earliest check has not arrived"
    if attempt is None:
        if now > trigger + timedelta(minutes=schedule.release_window_minutes):
            return "due", "catch up missed release window"
        return "due", "release window open"
    if attempt.status == "running":
        return "retry", "check committed release before resuming interrupted attempt"
    if attempt.next_retry and now < attempt.next_retry:
        return "waiting", "retry delay or polling interval"
    local_day = now.astimezone(ZoneInfo(schedule.timezone)).date()
    # Give delayed observations another window on the next session while retaining the gap.
    if not _is_session(schedule.calendar, local_day):
        return "waiting", "next release session"
    today_trigger = _trigger(schedule, local_day)
    if now < today_trigger:
        return "waiting", "next release window"
    if now > today_trigger + timedelta(minutes=schedule.deadline_minutes):
        return "skipped", "retry deadline passed; gap retained for next release window"
    return "retry", "upstream retry eligible"


def plan_due_jobs(
    now: datetime,
    schedules: Sequence[DatasetSchedule],
    state: ScheduleState,
) -> SchedulePlan:
    if now.utcoffset() is None:
        raise ValueError("schedule clock must have a timezone offset")
    plan = SchedulePlan()
    groups = {
        "due": plan.due,
        "waiting": plan.waiting,
        "skipped": plan.skipped,
        "retry": plan.retry,
    }
    for schedule in schedules:
        local_day = now.astimezone(ZoneInfo(schedule.timezone)).date()
        latest = _shift_session(schedule, local_day, -schedule.release_lag_sessions)
        latest -= timedelta(days=schedule.target_lag_days)
        stream = state.streams.get(schedule.key, StreamState())
        for period in _targets(schedule, latest, stream):
            status, reason = _status(schedule, period, now.astimezone(UTC), stream)
            groups[status].append(
                PlannedJob(
                    provider_id=schedule.provider_id,
                    dataset_id=schedule.dataset_id,
                    instrument_id=schedule.instrument_id,
                    target_period=period,
                    start=period - timedelta(days=schedule.lookback_days),
                    task_key=f"{schedule.key}/{period.isoformat()}",
                    status=status,
                    reason=reason,
                )
            )
    return plan
