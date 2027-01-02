"""Manual and scheduled collection commands for R2."""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated
from uuid import uuid4

import typer

from asset_data.cli.common import (
    EXIT_PARTIAL,
    EXIT_UPSTREAM,
    cli_settings,
    configuration_errors,
    parse_date,
    parse_datetime,
)
from asset_data.pipeline.planner import (
    DatasetSchedule,
    ScheduleState,
    load_schedules,
    mapped_dataset,
    plan_due_jobs,
)
from asset_data.pipeline.runtime import CollectionRunner, IngestionFailed
from asset_data.pipeline.sources import ApiInput, ResourceInput, input_mappings
from asset_data.pipeline.state import repair_after_rollback, run_schedule
from asset_data.settings import Settings
from asset_data.storage.object_store import S3ObjectStore

manual_app = typer.Typer(no_args_is_help=True, help="Collect a resource for a date range.")
schedule_app = typer.Typer(no_args_is_help=True, help="Preview, run or repair scheduled jobs.")


def register_collection(app: typer.Typer) -> None:
    app.add_typer(manual_app, name="manual", rich_help_panel="R2")
    app.add_typer(schedule_app, name="schedule", rich_help_panel="R2")


def _runner(settings: Settings) -> CollectionRunner:
    return CollectionRunner(S3ObjectStore.from_settings(settings), settings)


def _run_manual(source: ApiInput | ResourceInput, start: date, end: date) -> None:
    with configuration_errors():
        if start > end:
            raise ValueError("--start must be on or before --end")
        runner = _runner(cli_settings())
        mappings = input_mappings(source, runner.registry)
        targets = {mapped_dataset(m, runner.datasets) for m in mappings}
        if len(targets) != 1:
            raise ValueError("Ambiguous publication target")
        dataset = targets.pop()
    try:
        release = runner.ingest(dataset, [source], start, end, uuid4().hex, datetime.now(UTC))
    except (IngestionFailed, PermissionError, ValueError, KeyError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(EXIT_UPSTREAM) from error
    typer.echo(
        json.dumps(
            {
                "dataset_id": release.dataset_id,
                "release_id": release.release_id,
                "report_key": runner.last_report_key,
            }
        )
    )


@manual_app.command("collect")
def manual_collect(
    provider: Annotated[str, typer.Option("--provider")],
    start: Annotated[str, typer.Option("--start")],
    end: Annotated[str, typer.Option("--end")],
    resource: Annotated[str | None, typer.Option("--resource")] = None,
    instrument: Annotated[str | None, typer.Option("--instrument", hidden=True)] = None,
) -> None:
    """Collect an inclusive date range without advancing schedule checkpoints."""
    if resource and instrument is None:
        source = ResourceInput(provider, resource)
    elif instrument and resource is None:
        source = ApiInput(provider, instrument)
    else:
        raise typer.BadParameter("Specify one --resource or legacy --instrument")
    _run_manual(source, parse_date(start, "--start"), parse_date(end, "--end"))


def _schedule_inputs(settings: Settings, now: str | None) -> tuple[datetime, list[DatasetSchedule]]:
    clock = parse_datetime(now, "--now") if now else datetime.now(UTC)
    return clock, load_schedules(settings.config_root / "schedules.yaml")


@schedule_app.command("preview")
def schedule_preview(
    now: Annotated[str | None, typer.Option("--now")] = None,
    state: Annotated[Path | None, typer.Option("--state", exists=True, dir_okay=False)] = None,
) -> None:
    """Plan from local configuration and an optional ScheduleState JSON snapshot."""
    with configuration_errors():
        clock, schedules = _schedule_inputs(cli_settings(), now)
        snapshot = (
            ScheduleState.model_validate_json(state.read_bytes()) if state else ScheduleState()
        )
    typer.echo(plan_due_jobs(clock, schedules, snapshot).model_dump_json(indent=2))


@schedule_app.command("run")
def schedule_run(
    now: Annotated[str | None, typer.Option("--now")] = None,
) -> None:
    """Publish due targets and persist retry state and a run report."""
    with configuration_errors():
        settings = cli_settings()
        clock, schedules = _schedule_inputs(settings, now)
        runner = _runner(settings)
    report = run_schedule(clock, schedules, runner.store, runner)
    output = report.model_dump(mode="json")
    output.update(bucket=settings.r2_bucket, object_key=report.report_key)
    typer.echo(json.dumps(output, indent=2))
    if report.counts.get("failed"):
        raise typer.Exit(EXIT_PARTIAL if report.counts.get("published") else EXIT_UPSTREAM)


@schedule_app.command("repair")
def schedule_repair(
    dataset: Annotated[str, typer.Option("--dataset")],
    from_release: Annotated[str, typer.Option("--from-release")],
    restored_release: Annotated[str, typer.Option("--restored-release")],
) -> None:
    """After a guarded catalog rollback, requeue lost jobs while writers are paused."""
    with configuration_errors():
        store = S3ObjectStore.from_settings(cli_settings())
    counts = repair_after_rollback(store, dataset, from_release, restored_release)
    typer.echo(json.dumps({"requeued": counts}, indent=2))
