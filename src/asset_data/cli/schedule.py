"""Plan, run and repair scheduled publication to the configured R2 bucket."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from asset_data.cli.common import (
    EXIT_CONFIG,
    EXIT_PARTIAL,
    EXIT_UPSTREAM,
    cli_settings,
    parse_datetime,
)
from asset_data.pipeline.planner import (
    DatasetSchedule,
    ScheduleState,
    load_schedules,
    plan_due_jobs,
)
from asset_data.pipeline.runtime import CollectionRunner
from asset_data.pipeline.state import repair_after_rollback, run_schedule
from asset_data.settings import Settings
from asset_data.storage.object_store import S3ObjectStore

schedule_app = typer.Typer(no_args_is_help=True, help="Preview, run or repair scheduled jobs.")


def _schedules(settings: Settings) -> list[DatasetSchedule]:
    try:
        return load_schedules(settings.config_root / "schedules.yaml")
    except (KeyError, ValueError, FileNotFoundError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(EXIT_CONFIG) from error


@schedule_app.command("preview")
def schedule_preview(
    now: Annotated[str | None, typer.Option("--now")] = None,
    state: Annotated[Path | None, typer.Option("--state", exists=True, dir_okay=False)] = None,
) -> None:
    """Plan from local configuration and an optional ScheduleState JSON snapshot."""
    clock = parse_datetime(now, "--now") if now else datetime.now(UTC)
    schedules = _schedules(cli_settings())
    snapshot = ScheduleState.model_validate_json(state.read_bytes()) if state else ScheduleState()
    typer.echo(plan_due_jobs(clock, schedules, snapshot).model_dump_json(indent=2))


@schedule_app.command("run")
def schedule_run(
    now: Annotated[str | None, typer.Option("--now")] = None,
) -> None:
    """Publish due targets and persist retry state and a run report."""
    clock = parse_datetime(now, "--now") if now else datetime.now(UTC)
    settings = cli_settings()
    if not settings.r2_staging_accepted:
        typer.echo("Live scheduling requires ASSET_DATA_R2_STAGING_ACCEPTED=true", err=True)
        raise typer.Exit(EXIT_CONFIG)
    schedules = _schedules(settings)
    try:
        store = S3ObjectStore.from_settings(settings)
        runner = CollectionRunner(store, settings)
    except ValueError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(EXIT_CONFIG) from error
    report = run_schedule(clock, schedules, store, runner)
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
    store = S3ObjectStore.from_settings(cli_settings())
    counts = repair_after_rollback(store, dataset, from_release, restored_release)
    typer.echo(json.dumps({"requeued": counts}, indent=2))
