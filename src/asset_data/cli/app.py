"""Register the command groups available during the PostgreSQL migration."""

import typer

from asset_data.cli.ingest import register_ingestion
from asset_data.cli.legacy import register_legacy
from asset_data.cli.schedule import schedule_app

app = typer.Typer(no_args_is_help=True, help="Cross-asset data collection platform.")
register_ingestion(app)
app.add_typer(schedule_app, name="schedule", rich_help_panel="R2")
register_legacy(app)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
