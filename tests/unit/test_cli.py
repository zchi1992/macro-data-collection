from typer.testing import CliRunner

from asset_data.cli.app import EXIT_CONFIG, app

runner = CliRunner()


def test_registry_validate_command() -> None:
    result = runner.invoke(app, ["registry", "validate"])
    assert result.exit_code == 0
    assert '"instruments": 58' in result.stdout


def test_invalid_date_uses_config_exit_code() -> None:
    result = runner.invoke(
        app,
        ["backfill", "--instrument", "RATE_US_SOFR", "--start", "07/01/2026"],
    )
    assert result.exit_code == EXIT_CONFIG
    assert "--start must use YYYY-MM-DD" in result.stderr
