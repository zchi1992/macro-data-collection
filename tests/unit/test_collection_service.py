import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from asset_data.ingestion.runtime import ApiInput, CollectionRunner, IngestionFailed
from asset_data.ingestion.sources import replay_source
from asset_data.settings import Settings
from asset_data.storage.object_store import DigestMismatch, MemoryObjectStore
from asset_data.storage.parquet import read_records

DAY = date(2026, 7, 1)
NOW = datetime(2026, 7, 16, tzinfo=UTC)


def test_fred_index_fixture_does_not_return_sofr() -> None:
    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(), fixture=True)
    release = runner.ingest(
        "series_observations", [ApiInput("fred", "EQ_US_SP500")], DAY, DAY, "index", NOW
    )
    row = read_records(store, release.files[0])[0]
    assert (row["provider_symbol"], row["value"]) == ("SP500", Decimal("5200.25"))
    assert store.get(release.outcomes["fred"].raw_keys[0]).body == (
        Path("tests/fixtures/fred_index_close.json").read_bytes()
    )


@pytest.mark.parametrize(
    ("provider", "instrument", "dataset", "day"),
    [
        ("fred", "CMD_WTI", "series_observations", date(2026, 6, 30)),
        ("coinbase", "CRYPTO_ETHUSD", "market_bars", DAY),
    ],
)
def test_unmatched_fixture_never_publishes_another_symbol(provider, instrument, dataset, day):
    runner = CollectionRunner(MemoryObjectStore(), Settings(), fixture=True)
    with pytest.raises(IngestionFailed) as failed:
        runner.ingest(dataset, [ApiInput(provider, instrument)], day, day, "missing", NOW)
    assert not failed.value.outcomes[provider].raw_keys
    with pytest.raises(FileNotFoundError):
        runner.catalog.resolve(dataset)


@pytest.mark.parametrize(
    ("provider", "instrument", "dataset", "target", "count"),
    [
        ("ecb", "FX_EURUSD", "series_observations", DAY, 1),
        ("fred", "RATE_US_SOFR", "series_observations", date(2026, 6, 30), 2),
        ("us_treasury", "RATE_US_TSY_10Y", "series_observations", DAY, 1),
        ("ny_fed", "RATE_US_SOFR", "series_observations", DAY, 1),
        ("coinbase", "CRYPTO_BTCUSD", "market_bars", DAY, 1),
    ],
)
def test_provider_fixture_is_archived_and_published(provider, instrument, dataset, target, count):
    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(), fixture=True)
    release = runner.ingest(dataset, [ApiInput(provider, instrument)], target, target, "one", NOW)
    assert release.outcomes[provider].status == "success"
    rows = [row for f in release.files for row in read_records(store, f)]
    assert len(rows) == count
    key = release.outcomes[provider].raw_keys[0]
    assert store.get(key).body
    assert release.outcomes[provider].raw_manifests[0].startswith("ops/runs/one/")
    assert b"api_key" not in store.get(release.outcomes[provider].raw_manifests[0]).body

    manifest = release.outcomes[provider].raw_manifests[0]
    records, missing = replay_source(store, manifest)
    assert not missing
    assert len(records) == count
    for record, row in zip(records, rows, strict=True):
        assert record.observed_at == NOW
        assert record.instrument_id == instrument
        if provider == "coinbase":
            assert record.close == row["close"]
        else:
            assert record.value == row["value"]
            assert record.available_at == row["available_at"]


def test_alfred_fallback_replays_only_the_successful_snapshot() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if "output_type" in request.url.params:
            return httpx.Response(400, text="Series does not exist in ALFRED")
        return httpx.Response(
            200,
            json={"observations": [{"date": str(DAY), "value": "8", "realtime_start": str(DAY)}]},
        )

    store = MemoryObjectStore()
    runner = CollectionRunner(
        store,
        Settings(fred_api_key="test", max_http_attempts=2),
        transport=httpx.MockTransport(respond),
    )
    release = runner.ingest(
        "series_observations", [ApiInput("fred", "EQ_US_SP500")], DAY, DAY, "fallback", NOW
    )
    failed, success = release.outcomes["fred"].raw_manifests
    with pytest.raises(ValueError, match="HTTP"):
        replay_source(store, failed, runner.registry)
    records, _ = replay_source(store, success, runner.registry)
    assert records[0].provider_vintage_date is None
    assert records[0].available_at == read_records(store, release.files[0])[0]["available_at"]


def test_redirect_replay_preserves_original_vintage_request_without_credentials(caplog) -> None:
    caplog.set_level("INFO", logger="httpx")

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/download":
            return httpx.Response(302, headers={"location": "/download?X-Amz-Signature=temporary"})
        return httpx.Response(
            200, content=Path("tests/fixtures/fred_observations.json").read_bytes()
        )

    store = MemoryObjectStore()
    runner = CollectionRunner(
        store, Settings(fred_api_key="example"), transport=httpx.MockTransport(respond)
    )
    day = date(2026, 6, 30)
    release = runner.ingest(
        "series_observations", [ApiInput("fred", "RATE_US_SOFR")], day, day, "redirect", NOW
    )
    assert "temporary" not in caplog.text
    assert "example" not in caplog.text
    redirect, success = release.outcomes["fred"].raw_manifests
    for manifest in (redirect, success):
        body = store.get(manifest).body
        assert b"temporary" not in body
        assert b"example" not in body
    records, _ = replay_source(store, success, runner.registry)
    assert [r.provider_vintage_date for r in records] == [date(2026, 7, 1), date(2026, 7, 15)]


def test_replay_rejects_replaced_payload() -> None:
    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(), fixture=True)
    release = runner.ingest(
        "series_observations", [ApiInput("ecb", "FX_EURUSD")], DAY, DAY, "swap", NOW
    )
    outcome = release.outcomes["ecb"]
    key = outcome.raw_keys[0]
    store.put(key, store.get(key).body.replace(b"1.1750", b"1.9999"))
    with pytest.raises(DigestMismatch):
        replay_source(store, outcome.raw_manifests[0], runner.registry)


def test_treasury_replays_one_document_per_calendar_year_including_leap_year() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        year = request.url.params["field_tdr_date_value"]
        xml = Path("tests/fixtures/treasury_yield_curve.xml").read_bytes()
        return httpx.Response(200, content=xml.replace(b"2026", year.encode()))

    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(), transport=httpx.MockTransport(respond))
    release = runner.ingest(
        "series_observations",
        [ApiInput("us_treasury", "RATE_US_TSY_10Y")],
        date(2024, 1, 1),
        date(2025, 7, 1),
        "two-years",
        NOW,
    )
    first, second = release.outcomes["us_treasury"].raw_manifests
    for manifest, year in ((first, 2024), (second, 2025)):
        records, _ = replay_source(store, manifest, runner.registry)
        assert [row.observation_date for row in records] == [date(year, 7, 1)]


def test_raw_manifest_failure_stops_parsing_and_publication() -> None:
    class BrokenArchive(MemoryObjectStore):
        def put_if_absent(self, key, body, *, metadata=None):
            if key.startswith("ops/runs/fail/raw/"):
                raise OSError("archive unavailable")
            return super().put_if_absent(key, body, metadata=metadata)

    runner = CollectionRunner(BrokenArchive(), Settings(), fixture=True)
    with pytest.raises(IngestionFailed) as failed:
        runner.ingest("series_observations", [ApiInput("ecb", "FX_EURUSD")], DAY, DAY, "fail", NOW)
    result = failed.value.outcomes["ecb"]
    assert not result.raw_manifests
    assert result.rows_received == 0
    with pytest.raises(FileNotFoundError):
        runner.catalog.resolve("series_observations")


def test_failed_response_archived_before_retry_and_parser_failure() -> None:
    replies = iter([(503, b"busy"), (200, b"bad csv")])

    def respond(request: httpx.Request) -> httpx.Response:
        status, body = next(replies)
        return httpx.Response(status, content=body)

    store = MemoryObjectStore()
    runner = CollectionRunner(
        store, Settings(max_http_attempts=2), transport=httpx.MockTransport(respond)
    )
    with pytest.raises(IngestionFailed) as failure:
        runner.ingest("series_observations", [ApiInput("ecb", "FX_EURUSD")], DAY, DAY, "bad", NOW)
    outcome = failure.value.outcomes["ecb"]
    assert [store.get(key).body for key in outcome.raw_keys] == [b"busy", b"bad csv"]
    assert store.get(failure.value.report_key).body
    assert failure.value.report_key.startswith("ops/runs/bad/")
    snapshot = store.get(f"catalog/registry/{runner.registry.version}.json")
    assert snapshot.body == runner.registry.model_dump_json().encode()
    with pytest.raises(FileNotFoundError):
        runner.catalog.resolve("series_observations")


def test_api_quarantine_blocks_whole_file() -> None:
    body = Path("tests/fixtures/ecb_exr.csv").read_bytes().replace(b"1.1800", b"-100")
    runner = CollectionRunner(
        MemoryObjectStore(),
        Settings(),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body)),
    )
    with pytest.raises(IngestionFailed) as failure:
        runner.ingest(
            "series_observations", [ApiInput("ecb", "FX_EURUSD")], DAY, date(2026, 7, 2), "bad", NOW
        )
    report = json.loads(runner.store.get(failure.value.report_key).body)
    finding = report["ecb"]["quality_findings"][0]
    assert finding["instrument_id"] == "FX_EURUSD"
    assert finding["flags"][0]["rule_id"] == "fx_range"
    assert finding["flags"][0]["severity"] == "error"
    with pytest.raises(FileNotFoundError):
        runner.catalog.resolve("series_observations")


def test_new_tenor_cannot_inherit_another_tenors_success() -> None:
    runner = CollectionRunner(MemoryObjectStore(), Settings(), fixture=True)
    ten = ApiInput("us_treasury", "RATE_US_TSY_10Y")
    runner.ingest("series_observations", [ten], DAY, DAY, "first", NOW)
    with pytest.raises(IngestionFailed):
        runner.ingest(
            "series_observations",
            [ApiInput("us_treasury", "RATE_US_TSY_2Y")],
            DAY,
            DAY,
            "missing",
            NOW,
        )
    next_release = runner.ingest(
        "series_observations", [ApiInput("ecb", "FX_EURUSD")], DAY, DAY, "next", NOW
    )
    health = next_release.outcomes["us_treasury"]
    assert health.status == "failed"
    assert health.by_instrument["RATE_US_TSY_10Y"]["status"] == "success"
    assert health.by_instrument["RATE_US_TSY_2Y"]["last_success_at"] is None


def test_manual_r2_collection_requires_staging_acceptance(monkeypatch) -> None:
    import typer
    from typer.testing import CliRunner

    from asset_data.cli.ingest import register_ingestion

    monkeypatch.setattr(
        "asset_data.cli.ingest.get_settings", lambda: Settings(r2_staging_accepted=False)
    )
    app = typer.Typer()
    register_ingestion(app)
    result = CliRunner().invoke(
        app,
        [
            "ingest",
            "collect",
            "--provider",
            "ecb",
            "--instrument",
            "FX_EURUSD",
            "--start",
            str(DAY),
            "--end",
            str(DAY),
        ],
    )
    assert result.exit_code != 0
    assert "staging" in result.output.lower()


def test_backdated_schedule_clock_cannot_backdate_a_live_capture() -> None:
    body = Path("tests/fixtures/ecb_exr.csv").read_bytes()
    runner = CollectionRunner(
        MemoryObjectStore(),
        Settings(),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body)),
    )
    before_fetch = datetime.now(UTC)
    release = runner.ingest(
        "series_observations", [ApiInput("ecb", "FX_EURUSD")], DAY, DAY, "backdated", NOW
    )
    row = read_records(runner.store, release.files[0])[0]
    assert row["available_at"] == row["ingested_at"] >= before_fetch
    assert release.outcomes["ecb"].last_success_at >= row["ingested_at"]


def test_same_task_reuses_winning_release_after_pointer_conflict(monkeypatch) -> None:
    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(), fixture=True)
    competitor = CollectionRunner(store, Settings(), fixture=True)
    args = ("series_observations", [ApiInput("ecb", "FX_EURUSD")], DAY, DAY)
    task = "ecb/series_observations/FX_EURUSD/2026-07-01"
    winner = []
    publish = runner.catalog.publish

    def race(dataset, release, **kwargs):
        if not winner:
            winner.append(competitor.ingest(*args, "winner", NOW, task_key=task))
        publish(dataset, release, **kwargs)

    monkeypatch.setattr(runner.catalog, "publish", race)
    recovered = runner.ingest(*args, "loser", NOW, task_key=task)
    assert recovered.release_id == winner[0].release_id
    assert runner.catalog.resolve("series_observations") == recovered


@pytest.mark.parametrize("order", [("ny_fed", "fred"), ("fred", "ny_fed")])
def test_cross_source_quality_compares_visible_snapshots_in_either_order(order) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.stlouisfed.org":
            return httpx.Response(200, json={"observations": [{"date": str(DAY), "value": "9"}]})
        return httpx.Response(200, content=Path("tests/fixtures/ny_fed_rates.json").read_bytes())

    runner = CollectionRunner(
        MemoryObjectStore(), Settings(fred_api_key="test"), transport=httpx.MockTransport(respond)
    )
    for provider in order:
        release = runner.ingest(
            "series_observations", [ApiInput(provider, "RATE_US_SOFR")], DAY, DAY, provider, NOW
        )
    row = read_records(runner.store, release.files[-1])[0]
    assert row["quality_status"] == "warning"
    assert "cross_source_deviation" in row["quality_flags"]
    report = json.loads(runner.store.get(release.quality_report["report_key"]).body)
    finding = report[order[-1]]["quality_findings"][0]
    assert finding["instrument_id"] == "RATE_US_SOFR"
    assert finding["flags"] == json.loads(row["quality_flags"])


def test_later_capture_cannot_change_an_earlier_official_vintages_quality() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.stlouisfed.org":
            return httpx.Response(
                200,
                json={
                    "observations": [{"date": str(DAY), "value": "9", "realtime_start": str(DAY)}]
                },
            )
        return httpx.Response(200, content=Path("tests/fixtures/ny_fed_rates.json").read_bytes())

    runner = CollectionRunner(
        MemoryObjectStore(), Settings(fred_api_key="test"), transport=httpx.MockTransport(respond)
    )
    for provider in ("ny_fed", "fred"):
        release = runner.ingest(
            "series_observations", [ApiInput(provider, "RATE_US_SOFR")], DAY, DAY, provider, NOW
        )
    assert read_records(runner.store, release.files[-1])[0]["quality_status"] == "valid"


@pytest.mark.parametrize(
    ("provider", "instrument"),
    [
        ("fred", "RATE_US_SOFR"),
        ("us_treasury", "RATE_US_TSY_10Y"),
        ("ecb", "FX_EURUSD"),
        ("ny_fed", "RATE_US_SOFR"),
    ],
)
def test_dated_missing_value_is_reported_alongside_valid_later_observation(provider, instrument):
    import json
    from xml.etree import ElementTree

    if provider == "fred":
        body = json.dumps(
            {
                "observations": [
                    {"date": str(DAY), "value": "."},
                    {"date": "2026-07-02", "value": "3.55"},
                ]
            }
        ).encode()
    elif provider == "ecb":
        body = Path("tests/fixtures/ecb_exr.csv").read_bytes().replace(b"1.1750", b"")
    elif provider == "ny_fed":
        body = json.dumps(
            {
                "refRates": [
                    {"type": "SOFR", "effectiveDate": str(DAY), "percentRate": None},
                    {"type": "SOFR", "effectiveDate": "2026-07-02", "percentRate": 3.55},
                ]
            }
        ).encode()
    else:
        tree = ElementTree.parse("tests/fixtures/treasury_yield_curve.xml")
        entry = tree.getroot()[0]
        new_entry = ElementTree.fromstring(ElementTree.tostring(entry).replace(b"07-01", b"07-02"))
        fields = entry.find(".//{*}properties")
        fields.remove(fields.find("{*}BC_10YEAR"))
        tree.getroot().append(new_entry)
        body = ElementTree.tostring(tree.getroot())
    runner = CollectionRunner(
        MemoryObjectStore(),
        Settings(fred_api_key="test"),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body)),
    )
    release = runner.ingest(
        "series_observations",
        [ApiInput(provider, instrument)],
        date(2026, 6, 25),
        date(2026, 7, 2),
        "missing",
        NOW,
    )
    assert release.outcomes[provider].missing_ranges == ["2026-07-01"]
    assert sum(f.row_count for f in release.files) == 1
