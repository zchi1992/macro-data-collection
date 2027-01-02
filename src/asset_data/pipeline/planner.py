"""Plan daily publication targets using an explicit clock and persisted stream state."""

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from asset_data.metadata.references import ProviderSymbolConfig, load_references
from asset_data.metadata.registry import DatasetRegistry, read_document
from asset_data.utils.calendars import is_session, session_close, shift_session

DAY = timedelta(days=1)
Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]+$")]
JobStatus = Literal["due", "waiting", "skipped", "retry"]


class _Timing(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    frequency: Literal["daily"] = "daily"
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


class DatasetSchedule(_Timing):
    provider_id: Identifier
    dataset_id: Identifier
    resource_id: Identifier

    @property
    def key(self) -> str:
        return f"{self.provider_id}/{self.dataset_id}/{self.resource_id}"


class _StreamGroup(_Timing):
    resources: dict[Identifier, list[Identifier]] = Field(min_length=1)


class ScheduleConfig(BaseModel, extra="forbid"):
    schedules: dict[Identifier, _StreamGroup] = Field(min_length=1)
    policies: dict[str, dict[str, Any]]

    @classmethod
    def from_yaml(cls, path: Path) -> Self:
        return cls.model_validate(read_document(path))


def mapped_dataset(mapping: ProviderSymbolConfig, datasets: DatasetRegistry) -> str:
    """Only feeds with a versioned dataset mapping can publish to staging."""
    dataset_id = mapping.transform_json.get("dataset_id")
    version = mapping.transform_json.get("version")
    if not isinstance(dataset_id, str) or type(version) is not int:
        raise ValueError(f"No admitted dataset for {mapping.provider_id}/{mapping.dataset}")
    return datasets.get_dataset(dataset_id, version).dataset_id


def load_schedules(path: Path) -> list[DatasetSchedule]:
    references = load_references(path.parent)
    datasets = DatasetRegistry(path.parent)
    schedules: list[DatasetSchedule] = []
    for group in ScheduleConfig.from_yaml(path).schedules.values():
        for provider, resources in group.resources.items():
            if not resources or provider == "wind":
                raise ValueError(f"Expected HTTP resources for {provider}")
            for resource in resources:
                mappings = references.resource_mappings(provider, resource)
                targets = {mapped_dataset(m, datasets) for m in mappings}
                if len(targets) != 1:
                    raise ValueError(f"Ambiguous publication for {provider}/{resource}")
                schedules.append(
                    DatasetSchedule(
                        provider_id=provider,
                        resource_id=resource,
                        dataset_id=targets.pop(),
                        **group.model_dump(exclude={"resources"}),
                    )
                )
    if len({item.key for item in schedules}) != len(schedules):
        raise ValueError("duplicate schedule stream")
    return schedules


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
    resource_id: str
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


def _trigger(schedule: DatasetSchedule, day: date) -> datetime:
    if schedule.delay_after_close_minutes is not None:
        close = session_close(schedule.calendar, day)
        return close + timedelta(minutes=schedule.delay_after_close_minutes)
    return datetime.combine(day, schedule.earliest_check, tzinfo=ZoneInfo(schedule.timezone))


def in_release_window(now: datetime, schedule: DatasetSchedule) -> bool:
    local_day = now.astimezone(ZoneInfo(schedule.timezone)).date()
    for day in (local_day, local_day - DAY):
        if is_session(schedule.calendar, day):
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
            if is_session(schedule.calendar, day) or day == latest:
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
    if not is_session(schedule.calendar, period):
        return "skipped", "calendar closed"
    release_day = shift_session(schedule.calendar, period, schedule.release_lag_sessions)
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
    if not is_session(schedule.calendar, local_day):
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
        latest = shift_session(schedule.calendar, local_day, -schedule.release_lag_sessions)
        latest -= timedelta(days=schedule.target_lag_days)
        stream = state.streams.get(schedule.key, StreamState())
        for period in _targets(schedule, latest, stream):
            status, reason = _status(schedule, period, now.astimezone(UTC), stream)
            groups[status].append(
                PlannedJob(
                    provider_id=schedule.provider_id,
                    dataset_id=schedule.dataset_id,
                    resource_id=schedule.resource_id,
                    target_period=period,
                    start=period - timedelta(days=schedule.lookback_days),
                    task_key=f"{schedule.key}/{period.isoformat()}",
                    status=status,
                    reason=reason,
                )
            )
    return plan
