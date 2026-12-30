from datetime import UTC, date, datetime
from pathlib import Path
from shutil import copytree

import pytest

from asset_data.orchestration.planner import (
    Attempt,
    DatasetSchedule,
    ScheduleState,
    StreamState,
    plan_due_jobs,
)
from asset_data.orchestration.schedule import load_schedules


@pytest.mark.parametrize("stamp", ["2026-10-12T23:00:00Z", "2026-11-11T23:00:00Z"])
def test_government_securities_holidays_are_closed_for_treasury_and_sofr(stamp: str) -> None:
    schedule = load_schedules(Path("config/schedules.yaml"))
    jobs = plan_due_jobs(datetime.fromisoformat(stamp), schedule, ScheduleState()).jobs
    assert all(job.status == "skipped" for job in jobs if job.provider_id == "us_treasury")
    assert all(job.status == "waiting" for job in jobs if job.provider_id == "ny_fed")
    assert all(job.status == "waiting" for job in jobs if job.provider_id == "fred")


def test_schedule_must_match_the_admitted_dataset(tmp_path: Path) -> None:
    config = copytree("config", tmp_path / "config")
    path = config / "schedules.yaml"
    path.write_text(
        "policies: {}\n"
        "streams:\n"
        "  - schedule: {provider_id: fred, dataset_id: us_treasury_par_yield_curve}\n"
        "    instruments: [RATE_US_SOFR]\n"
    )
    with pytest.raises(ValueError, match="RATE_US_SOFR"):
        load_schedules(path)


@pytest.mark.parametrize(
    ("stamp", "status"),
    [
        ("2026-03-06T21:59:00+00:00", "waiting"),
        ("2026-03-06T22:00:00+00:00", "due"),
        ("2026-03-09T20:59:00+00:00", "waiting"),
        ("2026-03-09T21:00:00+00:00", "due"),
        ("2026-11-27T19:05:00+00:00", "due"),  # NYSE half-day after Thanksgiving
        ("2026-11-26T21:30:00+00:00", "skipped"),
    ],
)
def test_market_release_uses_exchange_sessions(stamp: str, status: str) -> None:
    schedule = DatasetSchedule(
        provider_id="fred",
        dataset_id="series",
        instrument_id="SP500",
        timezone="America/New_York",
        calendar="XNYS",
        delay_after_close_minutes=60,
    )
    plan = plan_due_jobs(datetime.fromisoformat(stamp), [schedule], ScheduleState())
    assert [job.status for job in plan.jobs] == [status]


def test_missed_invocations_catch_up_in_bounded_chunks() -> None:
    schedule = DatasetSchedule(
        provider_id="coinbase",
        dataset_id="market_bars",
        instrument_id="BTC",
        target_lag_days=1,
        lookback_days=3,
        catchup_limit=2,
    )
    state = ScheduleState(streams={schedule.key: StreamState(checkpoint=date(2026, 7, 1))})
    now = datetime(2026, 7, 12, 1, tzinfo=UTC)
    jobs = plan_due_jobs(now, [schedule], state).due
    assert [job.target_period for job in jobs] == [date(2026, 7, 2), date(2026, 7, 3)]
    assert jobs[0].start == date(2026, 6, 29)
    assert jobs[0].task_key == "coinbase/market_bars/BTC/2026-07-02"


def test_retry_deadline_defers_until_next_release_day() -> None:
    schedule = DatasetSchedule(
        provider_id="ecb",
        dataset_id="series",
        instrument_id="EUR",
        deadline_minutes=120,
    )
    target = date(2026, 7, 1)
    state = ScheduleState(
        streams={
            schedule.key: StreamState(
                periods={
                    target: Attempt(
                        count=3,
                        status="failed",
                        last_attempt=datetime(2026, 7, 1, 1, tzinfo=UTC),
                        next_retry=datetime(2026, 7, 1, 2, tzinfo=UTC),
                    )
                }
            )
        }
    )
    after_deadline = datetime(2026, 7, 1, 3, tzinfo=UTC)
    assert "deadline" in plan_due_jobs(after_deadline, [schedule], state).skipped[0].reason
    following_day = datetime(2026, 7, 2, 0, 30, tzinfo=UTC)
    assert plan_due_jobs(following_day, [schedule], state).retry[0].target_period == target
