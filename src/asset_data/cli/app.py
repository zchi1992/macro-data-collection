from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated
from uuid import UUID

import typer
from alembic import command
from alembic.config import Config

from asset_data.adapters import (
    CoinbaseAdapter,
    EcbAdapter,
    FredAdapter,
    NyFedAdapter,
    TreasuryAdapter,
)
from asset_data.adapters.base import AuthenticationError, ProviderAdapter
from asset_data.cli.ingest import register_ingestion
from asset_data.metadata.registry import CURVE, FUNDING
from asset_data.observability import configure_logging
from asset_data.orchestration.schedule import due_groups
from asset_data.orchestration.service import CollectionService, RunOutcome
from asset_data.pipeline.planner import (
    DatasetSchedule,
    ScheduleState,
    load_schedules,
    plan_due_jobs,
)
from asset_data.quality import QualityEngine, load_quality_rules
from asset_data.registry.loader import Registry, load_registry, registry_rows
from asset_data.settings import Settings, get_settings
from asset_data.storage.database import Repository, create_db_engine
from asset_data.storage.raw import LocalRawStore

app = typer.Typer(no_args_is_help=True, help="Cross-asset data collection platform.")
db_app = typer.Typer(no_args_is_help=True)
registry_app = typer.Typer(no_args_is_help=True)
sources_app = typer.Typer(no_args_is_help=True)
quality_app = typer.Typer(no_args_is_help=True)
runs_app = typer.Typer(no_args_is_help=True)
app.add_typer(db_app, name="db")
app.add_typer(registry_app, name="registry")
app.add_typer(sources_app, name="sources")
app.add_typer(quality_app, name="quality")
app.add_typer(runs_app, name="runs")
register_ingestion(app)
schedule_app = typer.Typer(no_args_is_help=True)
app.add_typer(schedule_app, name="schedule")

EXIT_SUCCESS = 0
EXIT_PARTIAL = 10
EXIT_CONFIG = 20
EXIT_QUALITY = 30
EXIT_UPSTREAM = 40
EXIT_INTERNAL = 50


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
    clock = _parse_datetime(now, "--now") if now else datetime.now(UTC)
    schedules = _schedules(_settings())
    snapshot = ScheduleState.model_validate_json(state.read_bytes()) if state else ScheduleState()
    typer.echo(plan_due_jobs(clock, schedules, snapshot).model_dump_json(indent=2))


@schedule_app.command("run")
def schedule_run(
    now: Annotated[str | None, typer.Option("--now")] = None,
    fixture: Annotated[
        bool, typer.Option("--fixture", help="Use the Treasury curve and FRED SOFR samples.")
    ] = False,
    offline: Annotated[
        bool, typer.Option("--offline", help="Keep fixture objects in memory.")
    ] = False,
) -> None:
    """Publish due targets and persist retry state and a run report."""
    from asset_data.pipeline.runtime import CollectionRunner
    from asset_data.pipeline.state import run_schedule
    from asset_data.storage.object_store import MemoryObjectStore, ObjectStore, S3ObjectStore

    clock = _parse_datetime(now, "--now") if now else datetime.now(UTC)
    settings = _settings()
    if offline and not fixture:
        typer.echo("--offline requires --fixture", err=True)
        raise typer.Exit(EXIT_CONFIG)
    if not fixture and not settings.r2_staging_accepted:
        typer.echo("Live scheduling requires ASSET_DATA_R2_STAGING_ACCEPTED=true", err=True)
        raise typer.Exit(EXIT_CONFIG)
    schedules = _schedules(settings)
    prefix = "fixtures/schedule" if fixture else ""
    if fixture:
        fixture_streams = {
            f"us_treasury/{CURVE}/daily_treasury_yield_curve",
            f"fred/{FUNDING}/SOFR",
        }
        schedules = [item for item in schedules if item.key in fixture_streams]
        if len(schedules) != len(fixture_streams):
            typer.echo("Treasury curve and FRED SOFR fixture schedules are required", err=True)
            raise typer.Exit(EXIT_CONFIG)
    store: ObjectStore
    try:
        store = (
            MemoryObjectStore() if offline else S3ObjectStore.from_settings(settings, prefix=prefix)
        )
    except ValueError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(EXIT_CONFIG) from error
    report = run_schedule(
        clock,
        schedules,
        store,
        CollectionRunner(store, settings, fixture=fixture),
    )
    object_key = f"{prefix}/{report.report_key}" if prefix and not offline else report.report_key
    typer.echo(
        json.dumps(
            {
                **report.model_dump(mode="json"),
                "object_key": object_key,
                "bucket": None if offline else settings.r2_bucket,
            },
            indent=2,
        )
    )
    if report.counts.get("failed"):
        raise typer.Exit(EXIT_PARTIAL if report.counts.get("published") else EXIT_UPSTREAM)


@schedule_app.command("repair")
def schedule_repair(
    dataset: Annotated[str, typer.Option("--dataset")],
    from_release: Annotated[str, typer.Option("--from-release")],
    restored_release: Annotated[str, typer.Option("--restored-release")],
    fixture: Annotated[bool, typer.Option("--fixture")] = False,
) -> None:
    """After a guarded catalog rollback, requeue lost jobs while writers are paused."""
    from asset_data.pipeline.state import repair_after_rollback
    from asset_data.storage.object_store import S3ObjectStore

    store = S3ObjectStore.from_settings(_settings(), prefix="fixtures/schedule" if fixture else "")
    counts = repair_after_rollback(store, dataset, from_release, restored_release)
    typer.echo(json.dumps({"requeued": counts}, indent=2))


@db_app.command("upgrade")
def db_upgrade(revision: str = "head") -> None:
    """Apply PostgreSQL migrations."""
    settings = _settings()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(config, revision)


@db_app.command("current")
def db_current() -> None:
    settings = _settings()
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", settings.database_url)
    command.current(config, verbose=True)


@registry_app.command("validate")
def registry_validate() -> None:
    registry = _registry()
    typer.echo(
        json.dumps(
            {
                "version": registry.version,
                "providers": len(registry.providers),
                "instruments": len(registry.instruments),
                "mappings": len(registry.mappings),
            },
            ensure_ascii=False,
        )
    )


@registry_app.command("sync")
def registry_sync() -> None:
    settings = _settings()
    registry = _registry()
    repository = Repository(create_db_engine(settings.database_url))
    repository.sync_registry(*registry_rows(registry))
    typer.echo(f"registry synced: {registry.version}")


@sources_app.command("verify")
def sources_verify(
    provider: Annotated[list[str] | None, typer.Option("--provider")] = None,
) -> None:
    settings = _settings()
    adapters = _adapters(settings)
    selected = provider or list(adapters)
    failures: dict[str, str] = {}
    authentication_failed = False
    for provider_id in selected:
        adapter = adapters.get(provider_id)
        if adapter is None:
            failures[provider_id] = "adapter not configured"
            continue
        try:
            adapter.healthcheck()
            typer.echo(f"{provider_id}: ok")
        except Exception as error:
            if isinstance(error, AuthenticationError):
                authentication_failed = True
            failures[provider_id] = f"{type(error).__name__}: {error}"
            typer.echo(f"{provider_id}: failed: {failures[provider_id]}", err=True)
    if failures:
        raise typer.Exit(EXIT_CONFIG if authentication_failed else EXIT_UPSTREAM)


@app.command("backfill")
def backfill(
    group: Annotated[str, typer.Option("--group")] = "available",
    start: Annotated[str | None, typer.Option("--start")] = None,
    end: Annotated[str | None, typer.Option("--end")] = None,
    instrument: Annotated[list[str] | None, typer.Option("--instrument")] = None,
) -> None:
    end_date = _parse_date(end, "--end") if end else date.today()
    start_date = _parse_date(start, "--start") if start else _five_years_before(end_date)
    _run_collection(
        group=group,
        instrument_ids=instrument,
        start=start_date,
        end=end_date,
        run_type="backfill",
        trigger="manual",
    )


@app.command("collect")
def collect(
    group: Annotated[str, typer.Option("--group")] = "available",
    as_of: Annotated[str | None, typer.Option("--as-of")] = None,
    instrument: Annotated[list[str] | None, typer.Option("--instrument")] = None,
) -> None:
    as_of_date = _parse_date(as_of, "--as-of") if as_of else date.today()
    _run_collection(
        group=group,
        instrument_ids=instrument,
        start=as_of_date - timedelta(days=12),
        end=as_of_date,
        run_type="incremental",
        trigger="manual",
    )


@app.command("collect-due")
def collect_due(
    now: Annotated[str | None, typer.Option("--now")] = None,
) -> None:
    current = _parse_datetime(now, "--now") if now else datetime.now(UTC)
    due = due_groups(current)
    registry = _registry()
    instrument_ids: list[str] = []
    if due.market:
        instrument_ids.extend(
            item.instrument_id
            for item in registry.instruments
            if item.asset_class != "crypto" and item.availability_status == "verified"
        )
    if due.crypto:
        instrument_ids.extend(
            item.instrument_id
            for item in registry.instruments
            if item.asset_class == "crypto" and item.availability_status == "verified"
        )
    instrument_ids = _mapped_instruments(registry, instrument_ids)
    if not instrument_ids:
        typer.echo("no collection group is due")
        return
    _run_collection(
        group="due",
        instrument_ids=instrument_ids,
        start=current.date() - timedelta(days=12),
        end=current.date(),
        run_type="incremental",
        trigger="schedule",
    )


@app.command("retry")
def retry(run_id: Annotated[UUID, typer.Option("--run-id")]) -> None:
    settings = _settings()
    repository = Repository(create_db_engine(settings.database_url))
    failed = repository.failed_items(run_id)
    if not failed:
        typer.echo("no failed items to retry")
        return
    instrument_ids = sorted(
        {str(item["instrument_id"]) for item in failed if item["instrument_id"]}
    )
    starts = [item["chunk_start"] for item in failed if item["chunk_start"]]
    ends = [item["chunk_end"] for item in failed if item["chunk_end"]]
    _run_collection(
        group="retry",
        instrument_ids=instrument_ids,
        start=min(starts) if starts else date.today() - timedelta(days=12),
        end=max(ends) if ends else date.today(),
        run_type="retry",
        trigger=f"retry:{run_id}",
    )


@quality_app.command("check")
def quality_check(run_id: Annotated[UUID, typer.Option("--run-id")]) -> None:
    settings = _settings()
    repository = Repository(create_db_engine(settings.database_url))
    issues = repository.quality_issues_for_run(run_id)
    typer.echo(json.dumps(issues, default=str, ensure_ascii=False, indent=2))
    if any(issue["severity"] == "error" for issue in issues):
        raise typer.Exit(EXIT_QUALITY)


@runs_app.command("show")
def runs_show(run_id: Annotated[UUID, typer.Option("--run-id")]) -> None:
    settings = _settings()
    repository = Repository(create_db_engine(settings.database_url))
    run = repository.get_run(run_id)
    if run is None:
        typer.echo(f"run not found: {run_id}", err=True)
        raise typer.Exit(EXIT_CONFIG)
    typer.echo(json.dumps(run, default=str, ensure_ascii=False, indent=2))


def _run_collection(
    *,
    group: str,
    instrument_ids: list[str] | None,
    start: date,
    end: date,
    run_type: str,
    trigger: str,
) -> None:
    settings = _settings()
    registry = _registry()
    selected = instrument_ids or _group_instruments(registry, group)
    if not selected:
        typer.echo("no mapped instruments selected", err=True)
        raise typer.Exit(EXIT_CONFIG)
    service = _service(settings, registry)
    outcome = service.collect(
        selected,
        start=start,
        end=end,
        run_type=run_type,
        trigger=trigger,
    )
    _print_outcome(outcome)
    if outcome.status == "partial":
        raise typer.Exit(EXIT_PARTIAL)
    if outcome.status == "quality_failed":
        raise typer.Exit(EXIT_QUALITY)
    if outcome.status == "config_failed":
        raise typer.Exit(EXIT_CONFIG)
    if outcome.status == "upstream_failed":
        raise typer.Exit(EXIT_UPSTREAM)
    if outcome.status == "internal_failed":
        raise typer.Exit(EXIT_INTERNAL)


def _service(settings: Settings, registry: Registry) -> CollectionService:
    repository = Repository(create_db_engine(settings.database_url))
    quality_rules = load_quality_rules(settings.config_root / "quality_rules.yaml")
    return CollectionService(
        repository=repository,
        raw_store=LocalRawStore(settings.raw_root),
        registry=registry,
        quality_engine=QualityEngine(quality_rules),
        adapters=_adapters(settings),
    )


def _adapters(settings: Settings) -> dict[str, ProviderAdapter]:
    return {
        "us_treasury": TreasuryAdapter(),
        "ny_fed": NyFedAdapter(),
        "fred": FredAdapter(settings.fred_api_key),
        "ecb": EcbAdapter(),
        "coinbase": CoinbaseAdapter(),
    }


def _group_instruments(registry: Registry, group: str) -> list[str]:
    # Keep the old group name as an alias for existing collection scripts.
    if group in {"available", "tier1"}:
        candidates = [
            item.instrument_id
            for item in registry.instruments
            if item.enabled and item.availability_status in {"verified", "credential_required"}
        ]
    elif group in {"market", "non_crypto"}:
        candidates = [
            item.instrument_id
            for item in registry.instruments
            if item.asset_class != "crypto" and item.enabled
        ]
    elif group == "crypto":
        candidates = [
            item.instrument_id
            for item in registry.instruments
            if item.asset_class == "crypto" and item.enabled
        ]
    else:
        typer.echo(f"unknown group: {group}", err=True)
        raise typer.Exit(EXIT_CONFIG)
    return _mapped_instruments(registry, candidates)


def _mapped_instruments(registry: Registry, candidates: list[str]) -> list[str]:
    mapped = {mapping.instrument_id for mapping in registry.mappings if mapping.enabled}
    return sorted(set(candidates) & mapped)


def _settings() -> Settings:
    settings = get_settings()
    configure_logging(settings.log_level)
    return settings


def _registry() -> Registry:
    return load_registry(_settings().config_root)


def _five_years_before(value: date) -> date:
    try:
        return value.replace(year=value.year - 5)
    except ValueError:
        return value.replace(year=value.year - 5, day=28)


def _parse_date(value: str, option: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        typer.echo(f"{option} must use YYYY-MM-DD", err=True)
        raise typer.Exit(EXIT_CONFIG) from error


def _parse_datetime(value: str, option: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        typer.echo(f"{option} must use ISO-8601 format", err=True)
        raise typer.Exit(EXIT_CONFIG) from error
    if parsed.tzinfo is None:
        typer.echo(f"{option} must include a timezone offset", err=True)
        raise typer.Exit(EXIT_CONFIG)
    return parsed


def _print_outcome(outcome: RunOutcome) -> None:
    typer.echo(
        json.dumps(
            {
                "run_id": str(outcome.run_id),
                "status": outcome.status,
                "success_count": outcome.success_count,
                "failure_count": outcome.failure_count,
                "quality_failure_count": outcome.quality_failure_count,
                "items": [item.__dict__ for item in outcome.items],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def main() -> None:
    app()


if __name__ == "__main__":
    main()
