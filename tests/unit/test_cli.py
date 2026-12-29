import json

from typer.testing import CliRunner

from asset_data.cli.app import EXIT_CONFIG, _group_instruments, _registry, app

runner = CliRunner()


def test_collection_defaults_to_available_sources(monkeypatch) -> None:
    groups = []
    monkeypatch.setattr(
        "asset_data.cli.app._run_collection", lambda **kw: groups.append(kw["group"])
    )
    for command in ("collect", "backfill"):
        result = runner.invoke(app, [command])
        assert result.exit_code == 0, result.output
    assert groups == ["available", "available"]

    registry = _registry()
    selected = _group_instruments(registry, "available")
    assert selected == _group_instruments(registry, "tier1")
    assert len(selected) == 13
    eur = registry.instrument("FX_EURUSD")
    eur.importance_tier = 2
    eur.availability_status = "credential_required"
    assert _group_instruments(registry, "available") == selected
    eur.availability_status = "pending"
    assert "FX_EURUSD" not in _group_instruments(registry, "available")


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


def test_schedule_preview_requires_no_credentials() -> None:
    result = runner.invoke(app, ["schedule", "preview", "--now", "2026-07-01T21:30:00Z"])
    assert result.exit_code == 0, result.output
    jobs = json.loads(result.stdout)["due"]
    assert any(job["task_key"] == "fred/series_observations/EQ_US_SP500/2026-07-01" for job in jobs)


def test_live_schedule_requires_staging_acceptance(monkeypatch) -> None:
    from asset_data.settings import get_settings

    monkeypatch.setenv("ASSET_DATA_R2_STAGING_ACCEPTED", "false")
    get_settings.cache_clear()
    result = runner.invoke(app, ["schedule", "run"])
    assert result.exit_code == EXIT_CONFIG
    assert "ASSET_DATA_R2_STAGING_ACCEPTED" in result.stderr
    get_settings.cache_clear()


def test_offline_fixture_schedule_publishes_ecb() -> None:
    result = runner.invoke(
        app, ["schedule", "run", "--fixture", "--offline", "--now", "2026-07-01T21:30:00Z"]
    )
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["counts"]["published"] == 1
    assert report["items"][0]["task_key"] == "ecb/series_observations/FX_EURUSD/2026-07-01"
