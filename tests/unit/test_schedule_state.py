from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sample_runner import SampleRunner

from asset_data.orchestration.planner import DatasetSchedule, PlannedJob
from asset_data.orchestration.state import Checkpoints
from asset_data.pipeline.planner import load_schedules
from asset_data.pipeline.runtime import CollectionRunner
from asset_data.pipeline.state import run_schedule
from asset_data.release.catalog import ReleaseCatalog
from asset_data.settings import Settings
from asset_data.storage.object_store import MemoryObjectStore, ObjectMetadata


class Publisher:
    def __init__(self) -> None:
        self.releases: dict[str, str] = {}
        self.publish_count = 0

    def published(self, job: PlannedJob) -> str | None:
        return self.releases.get(job.task_key)

    def collect(self, job: PlannedJob, run_id: str, now: datetime) -> str:
        self.publish_count += 1
        self.releases[job.task_key] = run_id
        return run_id


def test_pipeline_uses_independent_rates_checkpoints() -> None:
    schedules = load_schedules(Path("config/schedules.yaml"))
    fred = next(schedule for schedule in schedules if schedule.provider_id == "fred")
    store = MemoryObjectStore()
    store.put(
        "ops/checkpoints/fred/series_observations/RATE_US_SOFR.json",
        b'{"checkpoint":"2026-06-30","periods":{}}',
    )
    publisher = Publisher()
    now = datetime(2026, 7, 1, 21, tzinfo=UTC)
    assert run_schedule(now, [fred], store, publisher).counts == {"published": 1}
    assert run_schedule(now, [fred], store, publisher).counts == {"skipped": 1}
    assert publisher.publish_count == 1


def test_last_failed_source_appears_in_cycle_release() -> None:
    store = MemoryObjectStore()
    runner = SampleRunner(store, Settings())
    dataset = "us_overnight_rates"
    ny_fed = DatasetSchedule(
        provider_id="ny_fed", dataset_id=dataset, resource_id="reference_rates"
    )
    fred = DatasetSchedule(provider_id="fred", dataset_id=dataset, resource_id="SOFR")
    # NY Fed has a July 1 observation. The FRED fixture ends in June.
    report = run_schedule(datetime(2026, 7, 1, 21, tzinfo=UTC), [ny_fed, fred], store, runner)
    assert report.counts == {"published": 1, "failed": 1}
    latest = ReleaseCatalog(store).resolve(dataset)
    assert latest.outcomes["ny_fed"].status == "success"
    assert latest.outcomes["fred"].status == "failed"
    assert report.dataset_releases[dataset] == latest.release_id
    state = Checkpoints(store).load([ny_fed, fred])
    assert state.streams[ny_fed.key].checkpoint == date(2026, 7, 1)
    assert state.streams[fred.key].checkpoint is None


def test_published_job_recovers_checkpoint() -> None:
    class InterruptCheckpoint(MemoryObjectStore):
        def replace(
            self,
            key: str,
            body: bytes,
            *,
            expected_etag: str,
            metadata: Mapping[str, str] | None = None,
        ) -> ObjectMetadata:
            if b'"checkpoint":"2026-07-01"' in body and self.interrupt:
                self.interrupt = False
                raise OSError("interrupted checkpoint")
            return super().replace(key, body, expected_etag=expected_etag, metadata=metadata)

    store = InterruptCheckpoint()
    store.interrupt = True
    publisher = Publisher()
    schedule = DatasetSchedule(provider_id="ecb", dataset_id="series", resource_id="EUR")
    now = datetime(2026, 7, 1, 0, 30, tzinfo=UTC)
    with pytest.raises(OSError, match="interrupted checkpoint"):
        run_schedule(now, [schedule], store, publisher)
    report = run_schedule(now, [schedule], store, publisher)
    recovered = Checkpoints(store).load([schedule]).streams[schedule.key]
    assert recovered.checkpoint == date(2026, 7, 1) and publisher.publish_count == 1
    assert report.counts["recovered"] == 1
    assert run_schedule(now, [schedule], store, publisher).counts["skipped"] == 1
    assert store.get(report.report_key).body


def test_parallel_wakeup_honors_existing_attempt_lease() -> None:
    schedule = DatasetSchedule(provider_id="ecb", dataset_id="series", resource_id="EUR")
    now = datetime(2026, 7, 1, 0, 30, tzinfo=UTC)
    store = MemoryObjectStore()

    class Concurrent(Publisher):
        def collect(self, job: PlannedJob, run_id: str, at: datetime) -> str:
            other = run_schedule(at, [schedule], store, Publisher())
            assert other.counts == {"waiting": 1}
            return super().collect(job, run_id, at)

    report = run_schedule(now, [schedule], store, Concurrent())
    assert report.counts == {"published": 1}


def test_rollback_requeues_entire_lost_range_in_bounded_chunks() -> None:
    from asset_data.orchestration.state import repair_after_rollback
    from asset_data.storage.parquet import read_records

    store = MemoryObjectStore()
    sample = Path("tests/fixtures/ny_fed_rates.json").read_text()

    def response(request: httpx.Request) -> httpx.Response:
        day = request.url.params["endDate"]
        return httpx.Response(200, text=sample.replace("2026-07-01", day))

    runner = CollectionRunner(store, Settings(), transport=httpx.MockTransport(response))
    schedule = DatasetSchedule(
        provider_id="ny_fed",
        dataset_id="us_overnight_rates",
        resource_id="reference_rates",
        catchup_limit=2,
        lookback_days=0,
    )
    catalog = ReleaseCatalog(store)
    heads = []
    for day in range(1, 7):
        now = datetime(2026, 7, day, 21, tzinfo=UTC)
        report = run_schedule(now, [schedule], store, runner)
        heads.append(report.dataset_releases[schedule.dataset_id])
    catalog.recover(schedule.dataset_id, heads[0], expected_release_id=heads[-1])
    for _ in range(2):  # repeat before resuming after an interrupted repair
        assert repair_after_rollback(store, schedule.dataset_id, heads[-1], heads[0]) == {
            schedule.key: 5,
        }
    current = datetime(2026, 7, 6, 21, tzinfo=UTC)
    for batch in (2, 2, 1):
        assert run_schedule(current, [schedule], store, runner).counts == {"published": batch}
    release = catalog.resolve(schedule.dataset_id)
    days = {row["observation_date"] for file in release.files for row in read_records(store, file)}
    assert days == {date(2026, 7, day) for day in range(1, 7)}


def test_delayed_publication_persists_next_retry_and_resumes() -> None:
    class Delayed(Publisher):
        def collect(self, job: PlannedJob, run_id: str, now: datetime) -> str:
            if now.hour == 0:
                raise ValueError("upstream data absent")
            return super().collect(job, run_id, now)

    schedule = DatasetSchedule(provider_id="ecb", dataset_id="series", resource_id="EUR")
    now = datetime(2026, 7, 1, 0, 15, tzinfo=UTC)
    store = MemoryObjectStore()
    publisher = Delayed()
    failed = run_schedule(now, [schedule], store, publisher)
    assert failed.counts["failed"] == 1
    checkpoint = Checkpoints(store).load([schedule]).streams[schedule.key]
    assert checkpoint.checkpoint is None
    attempt = checkpoint.periods[now.date()]
    assert attempt.count == 1
    assert attempt.next_retry == now + timedelta(minutes=30)
    assert run_schedule(now, [schedule], store, publisher).counts["waiting"] == 1
    assert (
        run_schedule(now + timedelta(hours=1), [schedule], store, publisher).counts["published"]
        == 1
    )
