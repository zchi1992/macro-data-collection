import json
from shutil import copytree

import pytest
from sample_runner import SampleRunner
from typer.testing import CliRunner

from asset_data.cli.app import app
from asset_data.cli.common import EXIT_CONFIG, EXIT_PARTIAL, EXIT_UPSTREAM
from asset_data.cli.legacy import _group_instruments, _registry
from asset_data.release.catalog import ReleaseCatalog
from asset_data.settings import Settings
from asset_data.storage.object_store import MemoryObjectStore, S3ObjectStore

runner = CliRunner()


def test_help_distinguishes_r2_from_legacy_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "R2" in result.stdout and "Legacy PostgreSQL" in result.stdout
    assert "manual" in result.stdout and "schedule" in result.stdout


def test_old_ingest_group_is_unavailable():
    result = runner.invoke(app, ["ingest", "--help"])
    assert result.exit_code == 2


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


def test_schedule_preview_rejects_legacy_only_stream(monkeypatch, tmp_path) -> None:
    config = copytree("config", tmp_path / "config")
    path = config / "schedules.yaml"
    path.write_text(path.read_text().replace("[SOFR]", "[EQ_US_SP500]"))
    monkeypatch.setattr(
        "asset_data.cli.collection.cli_settings", lambda: Settings(config_root=config)
    )
    result = runner.invoke(app, ["schedule", "preview"])
    assert result.exit_code == EXIT_CONFIG
    assert "EQ_US_SP500" in result.stderr


def test_schedule_run_passes_all_streams_and_reports_the_live_key(monkeypatch):
    from asset_data.pipeline.state import ScheduleReport

    settings = Settings(r2_bucket="staging")
    store = MemoryObjectStore()
    monkeypatch.setattr("asset_data.cli.collection.cli_settings", lambda: settings)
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

    monkeypatch.setattr("asset_data.cli.collection.run_schedule", run)
    result = runner.invoke(app, ["schedule", "run"])
    assert result.exit_code == EXIT_PARTIAL, result.output
    report = json.loads(result.stdout)
    assert report["bucket"] == "staging"
    assert report["object_key"] == "ops/runs/test/report.json"


@pytest.fixture
def staging(monkeypatch) -> MemoryObjectStore:
    store = MemoryObjectStore()
    monkeypatch.setattr(S3ObjectStore, "from_settings", lambda settings: store)
    monkeypatch.setattr("asset_data.cli.collection.CollectionRunner", SampleRunner)
    return store


def _manual_command(provider: str, instrument: str) -> list[str]:
    return [
        "manual",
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


@pytest.mark.parametrize(
    "command",
    [
        _manual_command("ny_fed", "RATE_US_SOFR"),
        ["schedule", "run"],
        [
            "schedule",
            "repair",
            "--dataset",
            "us_overnight_rates",
            "--from-release",
            "old",
            "--restored-release",
            "restored",
        ],
    ],
)
def test_r2_commands_report_missing_credentials(command, monkeypatch):
    settings = Settings(r2_access_key_id=None)
    monkeypatch.setattr("asset_data.cli.common.get_settings", lambda: settings)
    result = runner.invoke(app, command)
    assert result.exit_code == EXIT_CONFIG, result.output
    assert "Configure the R2 endpoint" in result.stderr


@pytest.mark.parametrize(
    ("start", "message"),
    [
        ("07/01/2026", "--start must use YYYY-MM-DD"),
        ("2026-07-02", "--start must be on or before --end"),
    ],
)
def test_manual_collection_validates_dates_before_opening_r2(monkeypatch, start, message):
    def unexpected_store(*args, **kwargs):
        pytest.fail("Invalid dates must be rejected before opening R2")

    monkeypatch.setattr(S3ObjectStore, "from_settings", unexpected_store)
    command = _manual_command("ny_fed", "RATE_US_SOFR")
    command[command.index("--start") + 1] = start
    result = runner.invoke(app, command)
    assert result.exit_code == EXIT_CONFIG
    assert message in result.stderr


def test_manual_collection_reports_failed_attempt(staging, monkeypatch):
    from asset_data.pipeline.runtime import IngestionFailed

    def failed_attempt(*args, **kwargs):
        raise IngestionFailed({}, "ops/runs/test/report.json")

    monkeypatch.setattr(SampleRunner, "ingest", failed_attempt)
    result = runner.invoke(app, _manual_command("ny_fed", "RATE_US_SOFR"))
    assert result.exit_code == EXIT_UPSTREAM
    assert "ops/runs/test/report.json" in result.stderr


def test_manual_collect_publishes_mapped_dataset(staging, monkeypatch) -> None:
    levels = []
    monkeypatch.setattr("asset_data.cli.common.configure_logging", levels.append)
    monkeypatch.setattr("asset_data.cli.common.get_settings", lambda: Settings(log_level="WARNING"))
    result = runner.invoke(app, _manual_command("ny_fed", "RATE_US_SOFR"))
    assert result.exit_code == 0, result.output
    assert levels == ["WARNING"]
    release = ReleaseCatalog(staging).resolve("us_overnight_rates")
    assert json.loads(result.stdout)["release_id"] == release.release_id


def test_manual_collect_accepts_resource_without_instrument(staging) -> None:
    command = _manual_command("us_treasury", "daily_treasury_yield_curve")
    command[command.index("--instrument")] = "--resource"
    result = runner.invoke(app, command)
    assert result.exit_code == 0, result.output
    release = ReleaseCatalog(staging).resolve("us_treasury_par_yield_curve")
    assert sum(file.row_count for file in release.files) == 5
    stream = "us_treasury/us_treasury_par_yield_curve/daily_treasury_yield_curve"
    with pytest.raises(FileNotFoundError):
        staging.get(f"ops/checkpoints/{stream}.json")


def test_manual_collect_rejects_legacy_only_mapping(staging) -> None:
    result = runner.invoke(app, _manual_command("ecb", "FX_EURUSD"))
    assert result.exit_code == EXIT_CONFIG
    assert "FX_EURUSD" in result.stderr
    assert "admitted" in result.stderr


def test_manual_wind_is_unavailable() -> None:
    result = runner.invoke(app, ["manual", "wind", "--help"])
    assert result.exit_code == 2
