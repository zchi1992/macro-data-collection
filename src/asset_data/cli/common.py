"""Shared CLI settings, date parsing and exit codes."""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import date, datetime

import typer

from asset_data.observability import configure_logging
from asset_data.settings import Settings, get_settings

EXIT_PARTIAL = 10
EXIT_CONFIG = 20
EXIT_UPSTREAM = 40


def cli_settings() -> Settings:
    settings = get_settings()
    configure_logging(settings.log_level)
    return settings


@contextmanager
def configuration_errors() -> Generator[None]:
    """Report invalid arguments or missing configuration before starting a job."""
    try:
        yield
    except (KeyError, ValueError, FileNotFoundError, PermissionError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(EXIT_CONFIG) from error


def parse_date(value: str, option: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        typer.echo(f"{option} must use YYYY-MM-DD", err=True)
        raise typer.Exit(EXIT_CONFIG) from error


def parse_datetime(value: str, option: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        typer.echo(f"{option} must use ISO-8601 format", err=True)
        raise typer.Exit(EXIT_CONFIG) from error
    if parsed.tzinfo is None:
        typer.echo(f"{option} must include a timezone offset", err=True)
        raise typer.Exit(EXIT_CONFIG)
    return parsed
