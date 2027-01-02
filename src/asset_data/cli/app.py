"""Register the command groups available during the PostgreSQL migration."""

import typer

from asset_data.cli.collection import register_collection
from asset_data.cli.legacy import register_legacy

app = typer.Typer(no_args_is_help=True, help="Cross-asset data collection platform.")
register_collection(app)
register_legacy(app)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
