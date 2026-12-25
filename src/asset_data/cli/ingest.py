import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated
from uuid import uuid4

import typer

from asset_data.ingestion.file_import import ImportMapping
from asset_data.ingestion.runtime import ApiInput, CollectionRunner, FileInput, IngestionFailed
from asset_data.settings import get_settings
from asset_data.storage.object_store import S3ObjectStore

ingest_app = typer.Typer(no_args_is_help=True, help="Publish reviewed inputs to private R2.")


def register_ingestion(app: typer.Typer) -> None:
    app.add_typer(ingest_app, name="ingest")


def _run(source: ApiInput | FileInput, start: date, end: date) -> None:
    settings = get_settings()
    try:
        if not settings.r2_staging_accepted:
            raise ValueError("Verify the staging R2 probe and set ASSET_DATA_R2_STAGING_ACCEPTED")
        runner = CollectionRunner(S3ObjectStore.from_settings(settings), settings)
        if isinstance(source, FileInput):
            dataset = source.mapping.dataset_id
        else:
            mapping = runner.registry.mapping_for(source.instrument_id, source.provider_id)
            dataset = mapping.transform_json["contract_id"]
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
    """Collect a mapped provider feed for an inclusive date range."""
    _run(ApiInput(provider, instrument), _date(start), _date(end))


@ingest_app.command("wind")
def wind(
    path: Annotated[Path, typer.Argument(exists=True, dir_okay=False)],
    mapping: Annotated[Path, typer.Option("--mapping", exists=True, dir_okay=False)],
    start: Annotated[str, typer.Option("--start")],
    end: Annotated[str, typer.Option("--end")],
) -> None:
    """Import a locally authorized Wind CSV or Parquet export."""
    reviewed = ImportMapping.from_yaml(mapping)
    if not reviewed.authorized:
        raise typer.BadParameter(
            "Wind export storage authorization is required", param_hint="mapping"
        )
    _run(FileInput(path, reviewed), _date(start), _date(end))


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise typer.BadParameter("Dates must use YYYY-MM-DD") from error
