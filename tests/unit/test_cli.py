import json
from shutil import copytree

import pytest
from sample_runner import SampleRunner
from typer.testing import CliRunner

from asset_data.cli.app import app
from asset_data.cli.common import EXIT_CONFIG
from asset_data.cli.legacy import _group_instruments, _registry
from asset_data.release.catalog import ReleaseCatalog
from asset_data.settings import Settings
from asset_data.storage.object_store import MemoryObjectStore, S3ObjectStore

runner = CliRunner()


def test_help_distinguishes_r2_from_legacy_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "R2" in result.stdout and "Legacy PostgreSQL" in result.stdout


def test_collection_defaults_to_available_sources(monkeypatch) -> None:
    groups = []
    monkeypatch.setattr(
        "asset_data.cli.legacy._run_collection", lambda **kw: groups.append(kw["group"])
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
    assert {job["task_key"] for job in jobs} == {
        "us_treasury/us_treasury_par_yield_curve/daily_treasury_yield_curve/2026-07-01",
        "fred/us_overnight_rates/SOFR/2026-06-30",
        "ny_fed/us_overnight_rates/reference_rates/2026-06-30",
    }


@pytest.mark.parametrize("command", ["run", "repair"])
@pytest.mark.parametrize("flag", ["--fixture", "--offline"])
def test_schedule_has_no_test_modes(command, flag, monkeypatch):
    def unexpected_store(*args, **kwargs):
        pytest.fail("Invalid flags must be rejected before accessing R2")

    monkeypatch.setattr(S3ObjectStore, "from_settings", unexpected_store)
    result = runner.invoke(app, ["schedule", command, flag, "--help"])
    assert result.exit_code == 2
    assert "No such option" in result.output


def test_live_schedule_requires_staging_acceptance(monkeypatch) -> None:
    from asset_data.settings import get_settings

    monkeypatch.setenv("ASSET_DATA_R2_STAGING_ACCEPTED", "false")
    get_settings.cache_clear()
    result = runner.invoke(app, ["schedule", "run"])
    assert result.exit_code == EXIT_CONFIG
    assert "ASSET_DATA_R2_STAGING_ACCEPTED" in result.stderr
    get_settings.cache_clear()


def test_schedule_preview_rejects_legacy_only_stream(monkeypatch, tmp_path) -> None:
    config = copytree("config", tmp_path / "config")
    path = config / "schedules.yaml"
    path.write_text(path.read_text().replace("[SOFR]", "[EQ_US_SP500]"))
    monkeypatch.setattr(
        "asset_data.cli.schedule.cli_settings", lambda: Settings(config_root=config)
    )
    result = runner.invoke(app, ["schedule", "preview"])
    assert result.exit_code == EXIT_CONFIG
    assert "EQ_US_SP500" in result.stderr


def test_schedule_run_passes_all_streams_and_reports_the_live_key(monkeypatch):
    from asset_data.pipeline.state import ScheduleReport

    settings = Settings(r2_staging_accepted=True, r2_bucket="staging")
    store = MemoryObjectStore()
    monkeypatch.setattr("asset_data.cli.schedule.cli_settings", lambda: settings)
    monkeypatch.setattr(S3ObjectStore, "from_settings", lambda settings: store)

    def run(now, schedules, target, collector):
        assert target is store and collector.store is store
        assert collector.transport is None
        assert {s.provider_id for s in schedules} == {"fred", "us_treasury", "ny_fed"}
        return ScheduleReport(
            run_id="test",
            now=now,
            report_key="ops/runs/test/report.json",
            items=[],
            counts={"published": 2, "failed": 1},
            dataset_releases={},
        )

    monkeypatch.setattr("asset_data.cli.schedule.run_schedule", run)
    result = runner.invoke(app, ["schedule", "run"])
    assert result.exit_code == 10, result.output
    report = json.loads(result.stdout)
    assert report["bucket"] == "staging"
    assert report["object_key"] == "ops/runs/test/report.json"


@pytest.fixture
def staging(monkeypatch) -> MemoryObjectStore:
    store = MemoryObjectStore()
    monkeypatch.setattr(
        "asset_data.cli.ingest.get_settings", lambda: Settings(r2_staging_accepted=True)
    )
    monkeypatch.setattr(S3ObjectStore, "from_settings", lambda settings: store)
    monkeypatch.setattr(
        "asset_data.cli.ingest.CollectionRunner",
        SampleRunner,
    )
    return store


def _ingest_command(provider: str, instrument: str) -> list[str]:
    return [
        "ingest",
        "collect",
        "--provider",
        provider,
        "--instrument",
        instrument,
        "--start",
        "2026-07-01",
        "--end",
        "2026-07-01",
    ]


def test_ingest_collect_publishes_mapped_dataset(staging) -> None:
    result = runner.invoke(app, _ingest_command("ny_fed", "RATE_US_SOFR"))
    assert result.exit_code == 0, result.output
    release = ReleaseCatalog(staging).resolve("us_overnight_rates")
    assert json.loads(result.stdout)["release_id"] == release.release_id


def test_ingest_collect_accepts_resource_without_instrument(staging) -> None:
    command = _ingest_command("us_treasury", "daily_treasury_yield_curve")
    command[command.index("--instrument")] = "--resource"
    result = runner.invoke(app, command)
    assert result.exit_code == 0, result.output
    release = ReleaseCatalog(staging).resolve("us_treasury_par_yield_curve")
    assert sum(file.row_count for file in release.files) == 5


def test_ingest_collect_rejects_legacy_only_mapping(staging) -> None:
    result = runner.invoke(app, _ingest_command("ecb", "FX_EURUSD"))
    assert result.exit_code == 1
    assert "FX_EURUSD" in result.stderr
    assert "admitted" in result.stderr


def test_ingest_wind_is_unavailable() -> None:
    result = runner.invoke(app, ["ingest", "wind", "--help"])
    assert result.exit_code == 2
