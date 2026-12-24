"""Run eligible publication jobs against a versioned object-store checkpoint."""

from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Protocol, runtime_checkable
from uuid import uuid4

from pydantic import BaseModel

from asset_data.orchestration.planner import (
    Attempt,
    DatasetSchedule,
    PlannedJob,
    ScheduleState,
    StreamState,
    plan_due_jobs,
)
from asset_data.storage.catalog import ReleaseCatalog
from asset_data.storage.object_store import ObjectStore, WriteConflict
from asset_data.storage.writes import write_if_unchanged, write_immutable


class JobRunner(Protocol):
    def published(self, job: PlannedJob) -> str | None: ...
    def collect(self, job: PlannedJob, run_id: str, now: datetime) -> str: ...


@runtime_checkable
class CycleFinalizer(Protocol):
    def finalize_cycle(self) -> dict[str, str]: ...


class Checkpoints:
    def __init__(self, store: ObjectStore) -> None:
        self.store = store
        self.versions: dict[str, str | None] = {}

    def load(self, schedules: Sequence[DatasetSchedule]) -> ScheduleState:
        state = ScheduleState()
        for schedule in schedules:
            key = schedule.key
            try:
                obj = self.store.get(f"ops/checkpoints/{key}.json")
            except FileNotFoundError:
                self.versions[key] = None
                state.streams[key] = StreamState()
            else:
                self.versions[key] = obj.etag
                state.streams[key] = StreamState.model_validate_json(obj.body)
        return state

    def save(self, key: str, stream: StreamState) -> None:
        saved = write_if_unchanged(
            self.store,
            f"ops/checkpoints/{key}.json",
            stream.model_dump_json().encode(),
            expected_etag=self.versions[key],
        )
        self.versions[key] = saved.etag


def repair_after_rollback(
    store: ObjectStore,
    dataset_id: str,
    from_release: str,
    restored_release: str,
) -> dict[str, int]:
    """Requeue lost jobs under a writer pause following a catalog rollback."""
    catalog = ReleaseCatalog(store)
    restored = catalog.resolve(dataset_id)
    if restored.release_id != restored_release:
        raise WriteConflict("Latest release differs from the requested restored head")
    missing: dict[str, dict[date, datetime]] = {}
    confirmed: dict[str, date] = {}
    visited: set[str] = set()
    current = catalog.resolve(dataset_id, from_release)
    discarded = True
    while True:
        if current.release_id in visited:
            raise ValueError("Cycle in release history")
        visited.add(current.release_id)
        if current.release_id == restored_release:
            discarded = False
        for task_key in current.task_keys:
            provider, dataset, instrument, target = task_key.split("/")
            if dataset != dataset_id:
                raise ValueError("Task key and release dataset differ")
            stream_key = f"{provider}/{dataset}/{instrument}"
            day = date.fromisoformat(target)
            if discarded:
                missing.setdefault(stream_key, {})[day] = current.created_at
            elif stream_key in missing:
                missing[stream_key].pop(day, None)
                confirmed[stream_key] = max(day, confirmed.get(stream_key, day))
        if current.parent_release_id is None:
            break
        current = catalog.resolve(dataset_id, current.parent_release_id)
    if discarded:
        raise ValueError("Restored release is outside the original head's ancestry")
    checkpoints = Checkpoints(store)
    counts: dict[str, int] = {}
    for key, periods in missing.items():
        if not periods:
            continue
        provider, dataset, instrument = key.split("/")
        schedule = DatasetSchedule(
            provider_id=provider, dataset_id=dataset, instrument_id=instrument
        )
        stream = checkpoints.load([schedule]).streams[key]
        stream.checkpoint = confirmed.get(key)
        for day, at in periods.items():
            previous = stream.periods.get(day)
            stream.periods[day] = Attempt(
                count=previous.count if previous else 1,
                last_attempt=at,
                status="replay",
            )
        if catalog.resolve(dataset_id).release_id != restored_release:
            raise WriteConflict("Latest release changed during checkpoint repair")
        checkpoints.save(key, stream)
        counts[key] = len(periods)
    return counts


class RunItem(BaseModel):
    task_key: str
    status: str
    reason: str
    release_id: str | None = None


class ScheduleReport(BaseModel):
    run_id: str
    now: datetime
    report_key: str
    items: list[RunItem]
    counts: dict[str, int]
    dataset_releases: dict[str, str]


def _complete(stream: StreamState, period: date, attempt: Attempt, release: str) -> None:
    stream.checkpoint = max(period, stream.checkpoint or period)
    attempt.status = "published"
    attempt.release_id = release
    attempt.next_retry = None
    # Completed history is recorded in immutable reports and release manifests. Keep
    # outstanding holes even when a newer target has already advanced the high-water mark.
    stream.periods = {
        day: entry
        for day, entry in stream.periods.items()
        if entry.status != "published" or day == stream.checkpoint
    }


def _execute(
    job: PlannedJob,
    schedule: DatasetSchedule,
    stream: StreamState,
    checkpoints: Checkpoints,
    runner: JobRunner,
    run_id: str,
    now: datetime,
) -> RunItem:
    result = RunItem(task_key=job.task_key, status=job.status, reason=job.reason)
    if job.status not in {"due", "retry"}:
        return result
    period = job.target_period
    previous = stream.periods.get(period)
    if previous:
        committed = runner.published(job)
        if committed:
            _complete(stream, period, previous, committed)
            checkpoints.save(schedule.key, stream)
            return RunItem(
                task_key=job.task_key,
                status="recovered",
                reason="found committed release",
                release_id=committed,
            )
        if previous.status == "running" and previous.next_retry and now < previous.next_retry:
            return RunItem(task_key=job.task_key, status="waiting", reason="attempt lease active")
    count = (previous.count if previous else 0) + 1
    attempt = Attempt(
        status="running",
        count=count,
        last_attempt=now,
        next_retry=now + timedelta(hours=1),
    )
    stream.periods[period] = attempt
    checkpoints.save(schedule.key, stream)
    try:
        release = runner.collect(job, run_id, now)
        if not release:
            raise ValueError("no committed release")
    except Exception as error:
        attempts = schedule.retry_delays_minutes
        delay = max(schedule.poll_minutes, attempts[min(count, len(attempts)) - 1])
        attempt.status = "failed"
        attempt.next_retry = now + timedelta(minutes=delay)
        # Upstream exceptions can contain credential-bearing request URLs.
        result = RunItem(task_key=job.task_key, status="failed", reason=type(error).__name__)
    else:
        _complete(stream, period, attempt, release)
        result = RunItem(
            task_key=job.task_key,
            status="published",
            reason="release committed",
            release_id=release,
        )
    checkpoints.save(schedule.key, stream)
    return result


def run_schedule(
    now: datetime,
    schedules: Sequence[DatasetSchedule],
    store: ObjectStore,
    runner: JobRunner,
) -> ScheduleReport:
    checkpoints = Checkpoints(store)
    state = checkpoints.load(schedules)
    plan = plan_due_jobs(now, schedules, state)
    by_key = {schedule.key: schedule for schedule in schedules}
    run_id = str(uuid4())
    items: list[RunItem] = []
    releases: dict[str, str] = {}
    contended: set[str] = set()
    for job in plan.jobs:
        key = job.task_key.rsplit("/", 1)[0]
        if key in contended:
            items.append(RunItem(task_key=job.task_key, status="waiting", reason="stream busy"))
            continue
        try:
            item = _execute(job, by_key[key], state.streams[key], checkpoints, runner, run_id, now)
        except WriteConflict:
            # Another wakeup owns this stream. Plan it again from durable state next time.
            contended.add(key)
            item = RunItem(task_key=job.task_key, status="waiting", reason="concurrent checkpoint")
        items.append(item)
        if item.release_id:
            releases[job.dataset_id] = item.release_id
    if isinstance(runner, CycleFinalizer):
        releases.update(runner.finalize_cycle())
    report = ScheduleReport(
        run_id=run_id,
        now=now.astimezone(UTC),
        report_key=f"ops/runs/{run_id}/report.json",
        items=items,
        counts=dict(Counter(item.status for item in items)),
        dataset_releases=releases,
    )
    write_immutable(store, report.report_key, report.model_dump_json().encode())
    return report
