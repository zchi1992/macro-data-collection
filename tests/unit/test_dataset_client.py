import json
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path

import pytest

from asset_data.contracts import load_contract, standardize_record
from asset_data.domain import MarketBar
from asset_data.ingestion.file_import import ImportMapping
from asset_data.ingestion.runtime import ApiInput, CollectionRunner, FileInput
from asset_data.registry import load_registry
from asset_data.settings import Settings
from asset_data.storage.catalog import DatasetRelease, ReleaseCatalog
from asset_data.storage.object_store import MemoryObjectStore
from asset_data.storage.parquet import write_partitions
from quant_data_client import QuantDataClient

DAY = date(2026, 7, 1)
INGESTED = datetime(2026, 7, 3, tzinfo=UTC)
SERIES = "series_observations"


def observation(value=12, *, ingested_at=INGESTED, **overrides):
    return {
        "instrument_id": "FX_EURUSD",
        "provider_id": "ecb",
        "provider_symbol": "EXR/D.USD.EUR.SP00.A",
        "observation_date": DAY,
        "unit": "USD_per_EUR",
        "frequency": "daily",
        "value": Decimal(str(value)),
        "available_at": ingested_at,
        "ingested_at": ingested_at,
        "vintage_source": "ingestion_snapshot",
        "quality_status": "valid",
        **overrides,
    }


def publish(store, release_id, rows, *, dataset=SERIES, previous=None, registry=None, **kwargs):
    registry_key = None
    if registry:
        registry_key = f"catalog/registry/{registry.version}.json"
        store.put_if_absent(registry_key, registry.model_dump_json().encode())
    files = write_partitions(store, load_contract(dataset, 1), rows)
    release = DatasetRelease(
        release_id=release_id,
        dataset_id=dataset,
        files=[*(previous.files if previous else []), *files],
        parent_release_id=previous.release_id if previous else None,
        registry_key=registry_key,
        **kwargs,
    )
    ReleaseCatalog(store).publish(dataset, release)
    return release


def test_snapshot_visible_only_after_ingestion():
    store = MemoryObjectStore()
    publish(store, "initial", [observation()])
    client = QuantDataClient(store, release_id="initial")
    before = client.get_series_history(["FX_EURUSD"], DAY, DAY, date(2026, 7, 2))
    after = client.get_series_history(["FX_EURUSD"], DAY, DAY, date(2026, 7, 3))
    assert before.empty and after["value"].tolist() == [12]
    assert before.columns.tolist() == after.columns.tolist()
    assert after.columns[-3:].tolist() == ["provider", "provider_priority", "vintage_rank"]
    assert after["provider_id"].tolist() == ["ecb"]
    assert after["provider_symbol"].tolist() == ["EXR/D.USD.EUR.SP00.A"]
    assert after["provider"].tolist() == ["European Central Bank Data Portal"]
    assert after.attrs == {"dataset_id": SERIES, "release_id": "initial", "contract_version": 1}


def test_domain_quality_flags_return_rule_ids_and_keep_legacy_details():
    store = MemoryObjectStore()
    flag = {
        "rule_id": "cross_source_deviation",
        "severity": "warning",
        "message": "Different source values",
        "context": {"other_provider": "wind"},
    }
    publish(
        store,
        "flagged",
        [
            observation(quality_status="warning", quality_flags=json.dumps([flag, flag])),
            observation(observation_date=date(2026, 7, 2)),
        ],
    )
    client = QuantDataClient(store, release_id="flagged")
    frame = client.get_dataset("fx_reference_rates")
    assert "quality_status" not in frame
    assert frame["quality_flags"].tolist() == [["cross_source_deviation"], []]
    fields = client.describe_dataset("fx_reference_rates")["fields"]
    assert list(fields) == list(frame)
    assert fields["quality_flags"]["type"] == "list[string]"
    assert not fields["quality_flags"]["nullable"]
    history = client.get_series_history(["FX_EURUSD"], DAY, DAY)
    assert history["quality_status"].tolist() == ["warning"]
    assert history["quality_flags_json"].tolist() == [[flag, flag]]


def test_pinned_history_and_latest_preserve_versions_after_new_publication():
    store = MemoryObjectStore()
    first = publish(store, "first", [observation()])
    pinned = QuantDataClient(store, release_id="first")
    latest = QuantDataClient(store)
    assert latest.get_latest_series()["value"].tolist() == [12]
    later = datetime(2026, 7, 5, tzinfo=UTC)
    publish(store, "second", [observation(13, ingested_at=later)], previous=first)
    assert pinned.get_latest_series()["value"].tolist() == [12]
    assert latest.get_latest_series()["value"].tolist() == [13]
    revisions = latest.get_series_revisions("FX_EURUSD", DAY)
    assert revisions["version_no"].tolist() == [1, 2]
    assert revisions["is_current"].tolist() == [False, True]
    assert revisions["valid_to"].iloc[0] == later
    assert len(set(revisions["record_hash"])) == 2


def test_projection_prunes_date_bounds_and_filters_quarantine(monkeypatch):
    store = MemoryObjectStore()
    first = publish(store, "first", [observation(observation_date=date(2026, 6, 1))])
    # Simulate a pre-guard manifest. New publications reject this mixed file.
    legacy = write_partitions(
        store,
        load_contract(SERIES, 1),
        [
            observation(),
            observation(
                999, ingested_at=datetime(2026, 7, 4, tzinfo=UTC), quality_status="quarantined"
            ),
        ],
    )
    second = first.model_copy(
        update={
            "release_id": "second",
            "files": first.files + legacy,
            "contract_snapshot": None,
        }
    )
    store.put_if_absent(
        "catalog/series_observations/releases/second.json", second.model_dump_json().encode()
    )
    get = store.get

    def get_selected(key):
        assert key != first.files[0].key, "read a partition outside the requested date range"
        return get(key)

    monkeypatch.setattr(store, "get", get_selected)
    client = QuantDataClient(store, release_id="second")
    result = client.get_series_history(["FX_EURUSD"], DAY, DAY, columns=["value", "provider_id"])
    assert result.to_dict("records") == [{"value": 12, "provider_id": "ecb"}]
    visible = client.get_series_revisions("FX_EURUSD", DAY)
    assert visible["is_current"].tolist() == [True]
    assert visible["valid_to"].isna().all()
    assert visible["version_no"].tolist() == [1]
    assert client.get_series_history([], DAY, DAY).empty
    with pytest.raises(ValueError, match="column"):
        client.get_series_history(["FX_EURUSD"], DAY, DAY, columns=["typo"])


def test_freshness_and_instrument_list_use_pinned_registry_and_outcomes():
    store = MemoryObjectStore()
    registry = load_registry(Path("config"))
    registry.instrument("FX_EURUSD").display_name_en = "Pinned name"
    release = publish(
        store,
        "partial",
        [observation()],
        registry=registry,
        created_at=INGESTED,
        outcomes={
            "ecb": {"status": "success", "instrument_id": "FX_EURUSD", "last_success_at": INGESTED},
            "wind": {"status": "failed", "instrument_id": "FX_EURUSD", "missing_ranges": ["July"]},
        },
    )
    client = QuantDataClient(store, release_id=release.release_id)
    instruments = client.list_instruments(asset_class="fx", availability_status="verified")
    eur = instruments.set_index("instrument_id").loc["FX_EURUSD"]
    assert eur["display_name_en"] == "Pinned name"
    assert eur["default_provider_id"] == "ecb"
    fresh = client.get_freshness(["FX_EURUSD"]).iloc[0]
    assert fresh["freshness_status"] == "valid"
    assert fresh["latest_observation_date"] == DAY
    assert fresh["latest_ingested_at"] == INGESTED
    assert fresh["source_outcomes"]["wind"]["missing_ranges"] == ["July"]
    assert fresh["source_outcomes"]["ecb"]["last_success_at"] == INGESTED


def test_provider_vintage_available_before_backfill_and_ranked_by_provider_date():
    store = MemoryObjectStore()
    rows = [
        observation(
            value,
            instrument_id="RATE_US_SOFR",
            provider_id="fred",
            provider_symbol="SOFR",
            unit="percent",
            vintage_source="provider",
            provider_vintage_date=available.date(),
            available_at=available,
            ingested_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        for value, available in [(13, datetime(2026, 8, 1, tzinfo=UTC)), (12, INGESTED)]
    ]
    publish(store, "official", rows)
    client = QuantDataClient(store)
    assert client.get_series_history(["RATE_US_SOFR"], DAY, DAY, date(2026, 7, 10))[
        "value"
    ].tolist() == [12]
    assert client.get_latest_series()["value"].tolist() == [13]


def test_vintage_date_does_not_invent_a_release_or_observation_time():
    store = MemoryObjectStore()
    publish(
        store,
        "daily",
        [
            observation(
                instrument_id="RATE_US_SOFR",
                provider_id="fred",
                provider_symbol="SOFR",
                unit="percent",
                vintage_source="provider",
                provider_vintage_date=INGESTED.date(),
            )
        ],
    )
    client = QuantDataClient(store)
    rates = client.get_dataset("us_overnight_rates", start=DAY, end=DAY)
    assert rates["observation_date"].tolist() == [DAY]
    assert rates["observation_time"].isna().all()
    assert rates["release_at"].isna().all()
    assert not {"available_at", "vintage_source", "quality_status"} & set(rates)
    assert client.get_dataset("us_overnight_rates", vintage=DAY).empty
    fields = client.describe_dataset("us_overnight_rates")["fields"]
    assert list(fields) == list(rates)
    assert fields["observation_date"]["type"] == "date"
    assert fields["observation_time"]["type"] == "time"
    assert fields["observation_time"]["nullable"] and fields["release_at"]["nullable"]


def test_market_history_retains_optional_prices_and_latest_filters_by_instrument():
    store = MemoryObjectStore()
    contract = load_contract("market_bars", 1)
    bars = [
        standardize_record(
            contract,
            MarketBar(
                instrument_id="CRYPTO_BTCUSD",
                provider_id="coinbase",
                provider_symbol="BTC-USD",
                session_date=date(2026, 7, day),
                bar_time_utc=datetime(2026, 7, day, tzinfo=UTC),
                close=Decimal(close),
                open=Decimal(close),
                high=Decimal(close),
                low=Decimal(close),
                volume=Decimal("1234.5"),
                currency="USD",
                price_type="spot",
            ),
            ingested_at=INGESTED,
        )
        for day, close in [(1, 108), (2, 109)]
    ]
    publish(store, "bars", bars, dataset="market_bars")
    client = QuantDataClient(store)
    history = client.get_market_history(["CRYPTO_BTCUSD"], DAY, DAY)
    assert history["close"].tolist() == [108]
    assert client.get_market_history(["CRYPTO_BTCUSD"], DAY, DAY, vintage=DAY).empty
    daily = client.get_dataset("daily_spot_bars", start=DAY, end=DAY)
    assert daily["close"].tolist() == [108]
    assert daily["provider"].tolist() == ["coinbase"]
    assert daily["provider_code"].tolist() == ["BTC-USD"]
    assert daily["observation_date"].tolist() == [DAY]
    assert daily["observation_time"].tolist() == [time(0, 0)]
    assert daily["release_at"].isna().all()
    assert daily["quality_flags"].tolist() == [[]]
    assert "quality_status" not in daily
    assert "provider_symbol" not in daily
    assert "provider_id" not in daily
    assert list(client.describe_dataset("daily_spot_bars")["fields"]) == list(daily)
    assert history["adjusted_close"].isna().all()
    assert client.get_latest_market(["CRYPTO_BTCUSD"])["close"].tolist() == [109]
    assert client.get_latest_market(["CRYPTO_ETHUSD"]).empty


def test_later_incremental_snapshot_supersedes_official_vintage():
    store = MemoryObjectStore()
    shared = dict(
        instrument_id="RATE_US_SOFR", provider_id="fred", provider_symbol="SOFR", unit="percent"
    )
    rows = [
        observation(12, **shared, vintage_source="provider", provider_vintage_date=INGESTED.date()),
        observation(13, **shared, ingested_at=datetime(2026, 7, 6, tzinfo=UTC)),
    ]
    publish(store, "mixed-vintages", rows)
    client = QuantDataClient(store)
    assert client.get_latest_series()["value"].tolist() == [13]
    assert client.get_series_history(["RATE_US_SOFR"], DAY, DAY, date(2026, 7, 4))[
        "value"
    ].tolist() == [12]


def test_correction_to_same_official_vintage_is_visible_only_since_capture():
    store = MemoryObjectStore()
    shared = dict(
        instrument_id="RATE_US_SOFR",
        provider_id="fred",
        provider_symbol="SOFR",
        unit="percent",
        vintage_source="provider",
        provider_vintage_date=INGESTED.date(),
        available_at=INGESTED,
    )
    publish(
        store,
        "correction",
        [
            observation(12, **shared),
            observation(13, **shared, ingested_at=datetime(2026, 9, 1, tzinfo=UTC)),
        ],
    )
    client = QuantDataClient(store)
    assert client.get_series_history(["RATE_US_SOFR"], DAY, DAY, date(2026, 8, 31))[
        "value"
    ].tolist() == [12]
    assert client.get_latest_series()["value"].tolist() == [13]


def test_vintage_metadata_does_not_disclose_a_later_correction():
    store = MemoryObjectStore()
    later = datetime(2026, 7, 10, tzinfo=UTC)
    publish(store, "corrected", [observation(12), observation(13, ingested_at=later)])
    client = QuantDataClient(store, release_id="corrected")
    before = client.get_series_history(["FX_EURUSD"], DAY, DAY, date(2026, 7, 9))
    assert before[["value", "version_no", "is_current"]].values.tolist() == [[12, 1, True]]
    assert before["valid_to"].isna().all()
    revisions = client.get_series_revisions("FX_EURUSD", DAY)
    assert revisions["is_current"].tolist() == [False, True]
    assert revisions.iloc[0]["valid_to"] == later


def test_pinned_release_obeys_historical_provider_priority():
    store = MemoryObjectStore()
    registry = load_registry(Path("config"))
    registry.mapping_for("RATE_US_SOFR", "fred").priority = 0
    registry.mapping_for("RATE_US_SOFR", "fred").valid_from = date(2026, 7, 2)
    rows = [
        observation(
            value,
            instrument_id="RATE_US_SOFR",
            provider_id=provider,
            provider_symbol=symbol,
            unit="percent",
            observation_date=date(2026, 7, day),
        )
        for value, provider, symbol in [(12, "ny_fed", "525"), (13, "fred", "SOFR")]
        for day in (1, 2)
    ]
    publish(store, "priority", rows, registry=registry)
    history = QuantDataClient(store).get_series_history(["RATE_US_SOFR"], DAY, date(2026, 7, 2))
    assert history["provider_id"].tolist() == ["ny_fed", "fred"]
    assert history["value"].tolist() == [12, 13]


def test_freshness_retains_previous_instrument_outcome_for_the_same_provider():
    store = MemoryObjectStore()
    publish(
        store,
        "two-streams",
        [observation()],
        outcomes={
            "fred": {
                "status": "success",
                "instrument_id": "RATE_US_SOFR",
                "by_instrument": {
                    "RATE_US_SOFR": {"status": "success", "last_success_at": INGESTED.isoformat()},
                    "CREDIT_US_IG_OAS": {"status": "failed", "missing_ranges": ["July"]},
                },
            }
        },
    )
    result = QuantDataClient(store).get_freshness(["CREDIT_US_IG_OAS"])
    assert result.iloc[0]["source_outcomes"]["fred"]["status"] == "failed"


def test_pinned_reader_reports_both_fixture_sources_after_partial_import(tmp_path):
    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(), fixture=True)
    mapping = ImportMapping.from_yaml(Path("config/import_mappings/wind.yaml")).model_copy(
        update={"authorized": True, "admitted": True}
    )
    sample = tmp_path / "synthetic-wind.csv"
    sample.write_text("Symbol,Date,Value,Unit\nEURUSD.FX,2026-07-01,1.2,USD_per_EUR\n")
    wind = FileInput(sample, mapping)
    first = runner.ingest(SERIES, [wind], DAY, DAY, "wind-fixture", INGESTED)
    sample.write_text("Symbol,Date,Value,Unit\nEURUSD.FX,invalid,9,USD_per_EUR\n")
    second = runner.ingest(
        SERIES,
        [wind, ApiInput("ecb", "FX_EURUSD")],
        DAY,
        DAY,
        "partial-fixture",
        datetime(2026, 7, 4, tzinfo=UTC),
    )
    assert QuantDataClient(store, release_id=first.release_id).get_latest_series()[
        "value"
    ].tolist() == [Decimal("1.2")]
    client = QuantDataClient(store, release_id=second.release_id)
    assert client.get_latest_series()["value"].tolist() == [Decimal("1.175")]
    statuses = client.get_freshness(["FX_EURUSD"]).iloc[0]["source_outcomes"]
    assert statuses["ecb"]["status"] == "success"
    assert statuses["wind"]["status"] == "failed"
    assert statuses["wind"]["last_success_at"] == INGESTED


def test_legacy_snapshot_description_is_ignored_only_when_reading_releases():
    store = MemoryObjectStore()
    release = publish(store, "initial", [observation()])
    manifest = release.model_dump(mode="json")
    snapshot = manifest["contract_snapshot"]
    assert "grain" not in snapshot
    snapshot["grain"] = "Legacy description"
    store.put(
        f"catalog/{SERIES}/releases/initial.json",
        json.dumps(manifest).encode(),
    )
    resolved = ReleaseCatalog(store).resolve(SERIES, "initial")
    assert resolved.contract_snapshot == release.contract_snapshot
    snapshot["unknown"] = "unexpected"
    with pytest.raises(ValueError, match="unknown"):
        DatasetRelease.model_validate(manifest)


def test_domain_views_keep_pinned_metadata_and_units():
    store = MemoryObjectStore()
    client = QuantDataClient(store)
    assert client.list_datasets() == []
    assert client.get_freshness().empty
    assert client.list_instruments().empty
    rows = [observation()] + [
        observation(
            value,
            instrument_id=f"CREDIT_US_{rating}_OAS",
            provider_id="fred",
            provider_symbol=symbol,
            unit="percent",
        )
        for value, rating, symbol in [
            (1, "IG", "BAMLC0A0CM"),
            (3, "HY", "BAMLH0A0HYM2"),
        ]
    ]
    first = publish(store, "a", rows)
    publish(
        store, "b", [observation(77, ingested_at=datetime(2026, 8, 1, tzinfo=UTC))], previous=first
    )
    pinned = QuantDataClient(store, release_id="a")
    name = "us_corporate_credit_spreads"
    assert name in pinned.list_datasets()
    assert "daily_spot_bars" not in pinned.list_datasets()
    description = pinned.describe_dataset(name)
    assert "grain" not in description
    assert description["release_id"] == "a"
    assert description["fields"]["oas_pct"]["type"] == "decimal"
    assert "percent" in description["measures"]
    result = pinned.get_dataset(name)
    assert "provider_id" not in result
    assert result["provider"].tolist() == ["fred", "fred"]
    assert result["provider_code"].tolist() == ["BAMLH0A0HYM2", "BAMLC0A0CM"]
    assert "provider_symbol" not in result
    assert description["fields"]["provider_code"]["type"] == "string"
    assert description["fields"]["provider"]["type"] == "string"
    assert list(description["fields"]) == list(result)
    assert list(pinned.get_dataset(name, vintage=DAY)) == list(result)
    assert result["oas_pct"].tolist() == [3, 1]
    assert result.attrs["release_id"] == "a"
    assert result.attrs["dataset_id"] == name
    assert pinned.get_dataset(name, vintage=DAY).empty
    assert pinned.get_dataset("fx_reference_rates")["exchange_rate"].tolist() == [12]
    assert pinned.list_instruments().attrs["releases"] == {SERIES: "a"}
    assert pinned.get_freshness().attrs["releases"] == {SERIES: "a"}
    with pytest.raises(KeyError):
        client.get_dataset("unpublished")


def test_reader_rejects_reference_snapshot_substitution():
    store = MemoryObjectStore()
    release = publish(store, "a", [observation()])
    registry = load_registry(Path("config"))
    registry.instrument("FX_EURUSD").unit = "inverted"
    store.put(release.registry_key, registry.model_dump_json().encode())
    with pytest.raises(ValueError, match="referenced version"):
        QuantDataClient(store).get_latest_series()
