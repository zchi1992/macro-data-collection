"""Verify scheduled publication with recorded responses in an isolated R2 prefix."""

import argparse
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx

from asset_data.metadata.registry import CURVE, FUNDING
from asset_data.pipeline.planner import load_schedules
from asset_data.pipeline.runtime import CollectionRunner
from asset_data.pipeline.state import ScheduleReport, repair_after_rollback, run_schedule
from asset_data.release.catalog import ReleaseCatalog
from asset_data.settings import Settings
from asset_data.storage.object_store import MemoryObjectStore, ObjectStore, S3ObjectStore

PREFIX = "fixtures/schedule"
NOW = datetime(2026, 7, 1, 21, 30, tzinfo=UTC)
SAMPLES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
STREAMS = {f"us_treasury/{CURVE}/daily_treasury_yield_curve", f"fred/{FUNDING}/SOFR"}


def sample_transport(
    clock: Callable[[], datetime], *, treasury_file: str = "treasury_full_curve.xml"
) -> httpx.MockTransport:
    def respond(request: httpx.Request) -> httpx.Response:
        url = request.url
        if (
            url.host == "home.treasury.gov"
            and url.params.get("data") == "daily_treasury_yield_curve"
        ):
            return httpx.Response(
                200,
                content=(SAMPLES / treasury_file).read_bytes(),
                headers={"content-type": "application/xml"},
            )
        if url.host == "api.stlouisfed.org" and url.params.get("series_id") == "SOFR":
            document = json.loads((SAMPLES / "fred_observations.json").read_bytes())
            # Only return revisions available at the simulated capture time.
            cutoff = clock().astimezone(UTC).date().isoformat()
            document["observations"] = [
                row for row in document["observations"] if row.get("realtime_start", "") <= cutoff
            ]
            return httpx.Response(200, json=document)
        if url.host == "markets.newyorkfed.org" and url.path == "/api/rates/all/search.json":
            return httpx.Response(
                200,
                content=(SAMPLES / "ny_fed_rates.json").read_bytes(),
                headers={"content-type": "application/json"},
            )
        raise ValueError(f"No recorded response for {url.host}{url.path}")

    return httpx.MockTransport(respond)


def verify(store: ObjectStore, settings: Settings) -> ScheduleReport:
    schedules = load_schedules(settings.config_root / "schedules.yaml")
    selected = [schedule for schedule in schedules if schedule.key in STREAMS]
    if {schedule.key for schedule in selected} != STREAMS:
        raise ValueError("Treasury curve and FRED SOFR schedules are required")

    def clock() -> datetime:
        return NOW

    runner = CollectionRunner(
        store,
        settings.model_copy(update={"fred_api_key": "sample"}),
        clock=clock,
        transport=sample_transport(clock),
    )
    report = run_schedule(NOW, selected, store, runner)
    if ScheduleReport.model_validate_json(store.get(report.report_key).body) != report:
        raise ValueError("Stored schedule report differs from the scheduler output")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Use a fresh in-memory store")
    repair = parser.add_subparsers(dest="command").add_parser("repair", help="Repair sample state")
    repair.add_argument("--dataset", required=True)
    repair.add_argument("--from-release", required=True)
    repair.add_argument("--restored-release", required=True)
    args = parser.parse_args(argv)
    settings = Settings()
    if args.command == "repair" and args.offline:
        parser.error("Repair requires persisted sample state")
    store = (
        MemoryObjectStore()
        if args.offline
        else S3ObjectStore.from_settings(settings, prefix=PREFIX)
    )
    if args.command == "repair":
        counts = repair_after_rollback(
            store, args.dataset, args.from_release, args.restored_release
        )
        print(json.dumps({"requeued": counts}, indent=2))
        return 0

    report = verify(store, settings)
    output = report.model_dump(mode="json")
    output["bucket"] = None if args.offline else settings.r2_bucket
    output["object_key"] = report.report_key if args.offline else f"{PREFIX}/{report.report_key}"
    print(json.dumps(output, indent=2))
    if len(report.items) != len(STREAMS) or set(report.counts) - {
        "published",
        "recovered",
        "skipped",
    }:
        return 1
    catalog = ReleaseCatalog(store)
    for dataset in (CURVE, FUNDING):
        catalog.resolve(dataset)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
