import json
from datetime import UTC, date, datetime
from typing import Annotated
from uuid import uuid4

import typer

from asset_data.pipeline.planner import mapped_dataset
from asset_data.pipeline.runtime import ApiInput, CollectionRunner, IngestionFailed
from asset_data.pipeline.sources import ResourceInput, input_mappings
from asset_data.settings import get_settings
from asset_data.storage.object_store import S3ObjectStore

ingest_app = typer.Typer(no_args_is_help=True, help="Publish reviewed inputs to private R2.")


def register_ingestion(app: typer.Typer) -> None:
    app.add_typer(ingest_app, name="ingest", rich_help_panel="R2")


def _run(source: ApiInput | ResourceInput, start: date, end: date) -> None:
    settings = get_settings()
    try:
        if not settings.r2_staging_accepted:
            raise ValueError("Verify the staging R2 probe and set ASSET_DATA_R2_STAGING_ACCEPTED")
        runner = CollectionRunner(S3ObjectStore.from_settings(settings), settings)
        mappings = input_mappings(source, runner.registry)
        targets = {mapped_dataset(m, runner.datasets) for m in mappings}
        if len(targets) != 1:
            raise ValueError("Ambiguous publication target")
        dataset = targets.pop()
        release = runner.ingest(dataset, [source], start, end, uuid4().hex, datetime.now(UTC))
    except (ValueError, KeyError, PermissionError, IngestionFailed) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(
        json.dumps(
            {
                "dataset_id": release.dataset_id,
                "release_id": release.release_id,
                "report_key": runner.last_report_key,
            }
        )
    )


@ingest_app.command("collect")
def collect(
    provider: Annotated[str, typer.Option("--provider")],
    start: Annotated[str, typer.Option("--start")],
    end: Annotated[str, typer.Option("--end")],
    resource: Annotated[str | None, typer.Option("--resource")] = None,
    instrument: Annotated[str | None, typer.Option("--instrument", hidden=True)] = None,
) -> None:
    """Collect an admitted US rates feed for an inclusive date range."""
    if resource and instrument is None:
        _run(ResourceInput(provider, resource), _date(start), _date(end))
    elif instrument and resource is None:
        _run(ApiInput(provider, instrument), _date(start), _date(end))
    else:
        raise typer.BadParameter("Specify one --resource or legacy --instrument")


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise typer.BadParameter("Dates must use YYYY-MM-DD") from error
