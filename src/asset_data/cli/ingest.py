import json
from datetime import UTC, date, datetime
from typing import Annotated
from uuid import uuid4

import typer

from asset_data.pipeline.planner import mapped_dataset
from asset_data.pipeline.runtime import ApiInput, CollectionRunner, IngestionFailed
from asset_data.settings import get_settings
from asset_data.storage.object_store import S3ObjectStore

ingest_app = typer.Typer(no_args_is_help=True, help="Publish reviewed inputs to private R2.")


def register_ingestion(app: typer.Typer) -> None:
    app.add_typer(ingest_app, name="ingest")


def _run(source: ApiInput, start: date, end: date) -> None:
    settings = get_settings()
    try:
        if not settings.r2_staging_accepted:
            raise ValueError("Verify the staging R2 probe and set ASSET_DATA_R2_STAGING_ACCEPTED")
        runner = CollectionRunner(S3ObjectStore.from_settings(settings), settings)
        mapping = runner.registry.mapping_for(source.instrument_id, source.provider_id)
        dataset = mapped_dataset(mapping, runner.datasets)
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
    instrument: Annotated[str, typer.Option("--instrument")],
    start: Annotated[str, typer.Option("--start")],
    end: Annotated[str, typer.Option("--end")],
) -> None:
    """Collect an admitted US rates feed for an inclusive date range."""
    _run(ApiInput(provider, instrument), _date(start), _date(end))


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise typer.BadParameter("Dates must use YYYY-MM-DD") from error
