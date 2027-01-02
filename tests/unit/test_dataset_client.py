from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from asset_data.metadata.manifests import DatasetRelease
from asset_data.metadata.references import load_references
from asset_data.metadata.registry import DatasetRegistry
from asset_data.release.catalog import ReleaseCatalog
from asset_data.release.references import pin_references
from asset_data.storage.object_store import MemoryObjectStore
from asset_data.storage.parquet import write_partitions
from quant_data_client import QuantDataClient

DAY = date(2026, 7, 1)
INGESTED = datetime(2026, 7, 3, tzinfo=UTC)
FUNDING = "us_overnight_rates"
CURVE = "us_treasury_par_yield_curve"
SOFR = "RATE_US_SOFR"
TEN_YEAR = "RATE_US_TSY_10Y"


def observation(value=12, *, ingested_at=INGESTED, instrument_id=SOFR, **overrides):
    coordinates = (
        {
            "provider": "ny_fed",
            "provider_code": "525",
            "rate_pct": Decimal(str(value)),
        }
        if instrument_id == SOFR
        else {
            "provider": "us_treasury",
            "provider_code": "BC_10YEAR",
            "tenor": "10Y",
            "yield_pct": Decimal(str(value)),
        }
    )
    return {
        "instrument_id": instrument_id,
        "observation_date": DAY,
        "observation_time": None,
        "ingested_at": ingested_at,
        "release_at": None,
        "quality_flags": [],
        "provider_vintage_date": None,
        "revision_number": None,
        **coordinates,
        **overrides,
    }


def publish(store, release_id, rows, *, dataset=FUNDING, previous=None, registry=None, **kwargs):
    registry_key = pin_references(store, registry) if registry else None
    files = write_partitions(store, DatasetRegistry().get_dataset(dataset, 2), rows)
    release = DatasetRelease(
        contract_version=2,
        release_id=release_id,
        dataset_id=dataset,
        files=[*(previous.files if previous else []), *files],
        parent_release_id=previous.release_id if previous else None,
        registry_key=registry_key,
        **kwargs,
    )
    ReleaseCatalog(store).publish(dataset, release)
    return release


def test_display_name_comes_from_reader_notes_unless_pinned_in_a_legacy_release():
    import json

    store = MemoryObjectStore()
    publish(store, "first", [observation()])
    key = f"catalog/{FUNDING}/releases/first.json"
    manifest = json.loads(store.get(key).body)
    assert "name" not in manifest["contract_snapshot"]
    client = QuantDataClient(store, release_id="first")
    assert client.describe_dataset(FUNDING)["name"] == "Overnight funding rates"
    manifest["contract_snapshot"]["name"] = "Historical display title"
    store.put(key, json.dumps(manifest).encode())
    assert client.describe_dataset(FUNDING)["name"] == "Historical display title"


def test_independent_releases_and_native_columns():
    store = MemoryObjectStore()
    client = QuantDataClient(store)
    assert client.list_datasets() == []
    assert client.get_freshness().empty
    assert client.list_instruments().empty
    publish(store, "treasury", [observation("4.25", instrument_id=TEN_YEAR)], dataset=CURVE)
    assert client.list_datasets() == [CURVE]
    publish(store, "funding", [observation("3.68")])
    assert client.list_datasets() == [FUNDING, CURVE]

    pinned = QuantDataClient(store, release_id="treasury")
    assert pinned.list_datasets() == [CURVE]
    curve = pinned.get_dataset(CURVE, version=2)
    assert curve.attrs["release_id"] == "treasury"
    assert curve.attrs["dataset_id"] == CURVE
    assert curve.attrs["contract_version"] == 2
    assert curve[["tenor", "yield_pct"]].values.tolist() == [["10Y", Decimal("4.25")]]
    removed = {"curve_id", "provider", "provider_code", "unit"}
    assert removed.isdisjoint(curve)
    assert not {"rate_pct", "provider_id", "value", "provider_symbol"} & set(curve)
    description = pinned.describe_dataset(CURVE, version=2)
    assert description["release_id"] == "treasury"
    assert description["fields"]["yield_pct"]["unit"] == "percent"
    assert list(description["fields"]) == list(curve)
    assert list(pinned.get_dataset(CURVE, vintage=DAY)) == list(curve)
    assert pinned.get_dataset(CURVE, vintage=DAY).empty
    with pytest.raises(FileNotFoundError):
        pinned.get_dataset(FUNDING)
    with pytest.raises(FileNotFoundError):
        pinned.describe_dataset(FUNDING)
    with pytest.raises(ValueError, match="version"):
        pinned.get_dataset(CURVE, version=3)
    with pytest.raises(ValueError, match="version"):
        pinned.describe_dataset(CURVE, version=3)
    with pytest.raises(FileNotFoundError):
        QuantDataClient(store, release_id="missing").list_datasets()

    funding = client.get_dataset(FUNDING)
    assert funding.attrs["release_id"] == "funding"
    assert funding["rate_pct"].tolist() == [Decimal("3.68")]
    assert removed.isdisjoint(funding)
    assert "yield_pct" not in funding
    assert pinned.get_latest_series([SOFR]).empty
    assert client.get_latest_series()["instrument_id"].tolist() == [SOFR, TEN_YEAR]
    assert client.get_series_history([TEN_YEAR, SOFR], DAY, DAY).attrs["releases"] == {
        CURVE: "treasury",
        FUNDING: "funding",
    }


def test_snapshot_visible_only_after_ingestion():
    store = MemoryObjectStore()
    publish(store, "initial", [observation()])
    client = QuantDataClient(store, release_id="initial")
    before = client.get_series_history([SOFR], DAY, DAY, date(2026, 7, 2))
    after = client.get_series_history([SOFR], DAY, DAY, date(2026, 7, 3))
    assert before.empty and after["value"].tolist() == [12]
    assert before.columns.tolist() == after.columns.tolist()
    assert after.columns[-3:].tolist() == ["provider", "provider_priority", "vintage_rank"]
    assert after["provider_id"].tolist() == ["ny_fed"]
    assert after["provider_symbol"].tolist() == ["525"]
    assert after["provider"].tolist() == ["Federal Reserve Bank of New York"]
    assert after.attrs == {"dataset_id": FUNDING, "release_id": "initial", "contract_version": 2}


def test_native_quality_flags_preserve_warning_ids():
    store = MemoryObjectStore()
    publish(
        store,
        "flagged",
        [
            observation(quality_flags=["cross_source_deviation"]),
            observation(observation_date=date(2026, 7, 2)),
        ],
    )
    client = QuantDataClient(store, release_id="flagged")
    frame = client.get_dataset(FUNDING)
    assert "quality_status" not in frame
    assert frame["quality_flags"].tolist() == [["cross_source_deviation"], []]
    fields = client.describe_dataset(FUNDING)["fields"]
    assert list(fields) == list(frame)
    assert fields["quality_flags"]["type"] == "list[string]"
    assert not fields["quality_flags"]["nullable"]
    history = client.get_series_history([SOFR], DAY, DAY)
    assert history["quality_status"].tolist() == ["warning"]
    assert history["quality_flags_json"].tolist() == [["cross_source_deviation"]]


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
    revisions = latest.get_series_revisions(SOFR, DAY)
    assert revisions["version_no"].tolist() == [1, 2]
    assert revisions["is_current"].tolist() == [False, True]
    assert revisions["valid_to"].iloc[0] == later
    assert len(set(revisions["record_hash"])) == 2


def test_projection_prunes_date_bounds_and_rejects_invalid_columns(monkeypatch):
    store = MemoryObjectStore()
    first = publish(store, "first", [observation(observation_date=date(2026, 6, 1))])
    publish(store, "second", [observation()], previous=first)
    get = store.get

    def get_selected(key):
        assert key != first.files[0].key, "read a partition outside the requested date range"
        return get(key)

    monkeypatch.setattr(store, "get", get_selected)
    client = QuantDataClient(store, release_id="second")
    result = client.get_series_history([SOFR], DAY, DAY, columns=["value", "provider_id"])
    assert result.to_dict("records") == [{"value": 12, "provider_id": "ny_fed"}]
    assert client.get_dataset(FUNDING, start=DAY, end=DAY)["rate_pct"].tolist() == [12]
    assert client.get_series_history([], DAY, DAY).empty
    with pytest.raises(ValueError, match="column"):
        client.get_series_history([SOFR], DAY, DAY, columns=["typo"])


def test_freshness_and_instrument_list_use_pinned_registry_and_outcomes():
    store = MemoryObjectStore()
    registry = load_references(Path("config"))
    registry.instrument(SOFR).display_name_en = "Pinned name"
    release = publish(
        store,
        "partial",
        [observation()],
        registry=registry,
        created_at=INGESTED,
        outcomes={
            "ny_fed": {"status": "success", "instrument_id": SOFR, "last_success_at": INGESTED},
            "fred": {"status": "failed", "instrument_id": SOFR, "missing_ranges": ["July"]},
        },
    )
    client = QuantDataClient(store, release_id=release.release_id)
    instruments = client.list_instruments(asset_class="rate", availability_status="verified")
    assert instruments["instrument_id"].tolist() == [SOFR]
    assert client.get_freshness()["instrument_id"].tolist() == [SOFR]
    sofr = instruments.set_index("instrument_id").loc[SOFR]
    assert sofr["display_name_en"] == "Pinned name"
    assert sofr["default_provider_id"] == "ny_fed"
    fresh = client.get_freshness([SOFR]).iloc[0]
    assert fresh["freshness_status"] == "valid"
    assert fresh["latest_observation_date"] == DAY
    assert fresh["latest_ingested_at"] == INGESTED
    assert fresh["source_outcomes"]["fred"]["missing_ranges"] == ["July"]
    assert fresh["source_outcomes"]["ny_fed"]["last_success_at"] == INGESTED


def test_provider_vintage_available_before_backfill_and_ranked_by_provider_date():
    store = MemoryObjectStore()
    rows = [
        observation(
            value,
            provider="fred",
            provider_code="SOFR",
            provider_vintage_date=available.date(),
            ingested_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        for value, available in [(13, datetime(2026, 8, 1, tzinfo=UTC)), (12, INGESTED)]
    ]
    publish(store, "official", rows)
    client = QuantDataClient(store)
    assert client.get_series_history([SOFR], DAY, DAY, date(2026, 7, 10))["value"].tolist() == [12]
    assert client.get_latest_series()["value"].tolist() == [13]


def test_vintage_date_does_not_invent_a_release_or_observation_time():
    store = MemoryObjectStore()
    publish(
        store,
        "daily",
        [
            observation(
                provider="fred",
                provider_code="SOFR",
                provider_vintage_date=INGESTED.date(),
            )
        ],
    )
    client = QuantDataClient(store)
    rates = client.get_dataset(FUNDING, start=DAY, end=DAY)
    assert rates["observation_date"].tolist() == [DAY]
    assert rates["observation_time"].isna().all()
    assert rates["release_at"].isna().all()
    assert not {"provider_vintage_date", "revision_number", "available_at", "quality_status"} & set(
        rates
    )
    assert client.get_dataset(FUNDING, vintage=DAY).empty
    fields = client.describe_dataset(FUNDING)["fields"]
    assert list(fields) == list(rates)
    assert fields["observation_date"]["type"] == "date"
    assert fields["observation_time"]["type"] == "time"
    assert fields["observation_time"]["nullable"] and fields["release_at"]["nullable"]


def test_later_incremental_snapshot_supersedes_official_vintage():
    store = MemoryObjectStore()
    shared = dict(provider="fred", provider_code="SOFR")
    rows = [
        observation(12, **shared, provider_vintage_date=INGESTED.date()),
        observation(13, **shared, ingested_at=datetime(2026, 7, 6, tzinfo=UTC)),
    ]
    publish(store, "mixed-vintages", rows)
    client = QuantDataClient(store)
    assert client.get_latest_series()["value"].tolist() == [13]
    assert client.get_series_history([SOFR], DAY, DAY, date(2026, 7, 4))["value"].tolist() == [12]


def test_correction_to_same_official_vintage_is_visible_only_since_capture():
    store = MemoryObjectStore()
    shared = dict(
        provider="fred",
        provider_code="SOFR",
        provider_vintage_date=INGESTED.date(),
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
    assert client.get_series_history([SOFR], DAY, DAY, date(2026, 8, 31))["value"].tolist() == [12]
    assert client.get_latest_series()["value"].tolist() == [13]


def test_vintage_metadata_does_not_disclose_a_later_correction():
    store = MemoryObjectStore()
    later = datetime(2026, 7, 10, tzinfo=UTC)
    publish(store, "corrected", [observation(12), observation(13, ingested_at=later)])
    client = QuantDataClient(store, release_id="corrected")
    before = client.get_series_history([SOFR], DAY, DAY, date(2026, 7, 9))
    assert before[["value", "version_no", "is_current"]].values.tolist() == [[12, 1, True]]
    assert before["valid_to"].isna().all()
    revisions = client.get_series_revisions(SOFR, DAY)
    assert revisions["is_current"].tolist() == [False, True]
    assert revisions.iloc[0]["valid_to"] == later


def test_pinned_release_obeys_historical_provider_priority():
    store = MemoryObjectStore()
    registry = load_references(Path("config"))
    registry.mapping_for(SOFR, "fred").priority = 0
    registry.mapping_for(SOFR, "fred").valid_from = date(2026, 7, 2)
    rows = [
        observation(
            value,
            provider=provider,
            provider_code=symbol,
            observation_date=date(2026, 7, day),
        )
        for value, provider, symbol in [(12, "ny_fed", "525"), (13, "fred", "SOFR")]
        for day in (1, 2)
    ]
    publish(store, "priority", rows, registry=registry)
    history = QuantDataClient(store).get_series_history([SOFR], DAY, date(2026, 7, 2))
    assert history["provider_id"].tolist() == ["ny_fed", "fred"]
    assert history["value"].tolist() == [12, 13]
    funding = QuantDataClient(store).get_dataset(FUNDING)
    assert {"provider", "provider_code", "unit"}.isdisjoint(funding)
    assert history["unit"].tolist() == ["percent", "percent"]
    assert funding["rate_pct"].tolist() == [12, 13]


def test_freshness_preserves_per_tenor_outcomes_with_independent_heads():
    store = MemoryObjectStore()
    publish(
        store,
        "yields",
        [observation(instrument_id=TEN_YEAR)],
        dataset=CURVE,
        outcomes={
            "us_treasury": {
                "status": "success",
                "instrument_id": TEN_YEAR,
                "by_instrument": {
                    TEN_YEAR: {"status": "success", "last_success_at": INGESTED.isoformat()},
                    "RATE_US_TSY_2Y": {"status": "failed", "missing_ranges": ["July"]},
                },
            }
        },
    )
    publish(store, "funding", [observation()], outcomes={"ny_fed": {"status": "success"}})
    client = QuantDataClient(store)
    result = client.get_freshness().set_index("instrument_id")
    assert result.loc["RATE_US_TSY_2Y", "source_outcomes"]["us_treasury"]["status"] == "failed"
    assert result.loc["RATE_US_TSY_2Y", "freshness_status"] == "missing"
    assert result.loc[TEN_YEAR, "source_outcomes"]["us_treasury"]["status"] == "success"
    assert set(result.loc[SOFR, "source_outcomes"]) == {"ny_fed"}
    assert set(client.list_instruments()["instrument_id"]) == set(result.index)
    assert result.attrs["releases"] == {CURVE: "yields", FUNDING: "funding"}


def test_reader_rejects_reference_snapshot_substitution():
    store = MemoryObjectStore()
    release = publish(store, "a", [observation()])
    registry = load_references(Path("config"))
    registry.instrument(SOFR).unit = "inverted"
    store.put(release.registry_key, registry.model_dump_json().encode())
    with pytest.raises(ValueError, match="referenced version"):
        QuantDataClient(store).get_latest_series()


@pytest.mark.parametrize("dataset_id", ["series_observations", "market_bars", "fx_reference_rates"])
def test_reader_rejects_retired_datasets_before_opening_their_catalog(dataset_id):
    client = QuantDataClient(MemoryObjectStore())
    with pytest.raises(KeyError):
        client.get_dataset(dataset_id)
    with pytest.raises(KeyError):
        client.describe_dataset(dataset_id)


def test_native_vintage_ranks_only_sources_known_on_the_requested_day():
    store = MemoryObjectStore()
    publish(
        store,
        "backfilled",
        [
            observation(12),
            observation(
                13,
                provider="fred",
                provider_code="SOFR",
                provider_vintage_date=date(2026, 7, 2),
                ingested_at=datetime(2026, 12, 1, tzinfo=UTC),
            ),
        ],
    )
    client = QuantDataClient(store, release_id="backfilled")
    assert client.get_dataset(FUNDING, vintage=DAY).empty
    early = client.get_dataset(FUNDING, vintage=date(2026, 7, 2))
    assert early["rate_pct"].tolist() == [13]
    later = client.get_dataset(FUNDING, vintage=date(2026, 7, 3))
    assert later["rate_pct"].tolist() == [12]


def test_curve_correction_preserves_other_maturities_for_the_same_day():
    store = MemoryObjectStore()
    first = publish(
        store,
        "original",
        [
            observation(4, instrument_id=TEN_YEAR),
            observation(3, instrument_id="RATE_US_TSY_2Y", tenor="2Y", provider_code="BC_2YEAR"),
        ],
        dataset=CURVE,
    )
    publish(
        store,
        "updated",
        [observation(5, instrument_id=TEN_YEAR, ingested_at=datetime(2026, 7, 4, tzinfo=UTC))],
        dataset=CURVE,
        previous=first,
    )
    pinned = QuantDataClient(store, release_id="original")
    current = QuantDataClient(store)
    assert pinned.get_dataset(CURVE).set_index("tenor")["yield_pct"].to_dict() == {
        "2Y": 3,
        "10Y": 4,
    }
    assert current.get_dataset(CURVE).set_index("tenor")["yield_pct"].to_dict() == {
        "2Y": 3,
        "10Y": 5,
    }
    assert current.get_series_revisions(TEN_YEAR, DAY)["value"].tolist() == [4, 5]


def test_missing_pinned_definition_cannot_fall_back_to_local_metadata():
    store = MemoryObjectStore()
    release = publish(store, "unbound", [observation()])
    release.contract_snapshot = None
    store.put(f"catalog/{FUNDING}/releases/unbound.json", release.model_dump_json().encode())
    client = QuantDataClient(store, release_id="unbound")
    with pytest.raises(ValueError, match="definition"):
        client.get_dataset(FUNDING)
    with pytest.raises(ValueError, match="definition"):
        client.describe_dataset(FUNDING)
    with pytest.raises(ValueError, match="definition"):
        client.list_instruments()
    with pytest.raises(ValueError, match="definition"):
        client.list_datasets()


def test_identical_values_keep_both_sources_but_return_one_public_row():
    from asset_data.storage.parquet import read_records

    store = MemoryObjectStore()
    release = publish(
        store, "two-sources", [observation(), observation(provider="fred", provider_code="SOFR")]
    )
    assert len({part.sha256 for part in release.files}) == 2
    rows = [row for part in release.files for row in read_records(store, part)]
    assert rows[0] == rows[1]
    assert {"provider", "provider_code", "unit", "curve_id"}.isdisjoint(rows[0])
    client = QuantDataClient(store, release_id="two-sources")
    assert client.get_dataset(FUNDING)["rate_pct"].tolist() == [12]
    assert client.get_series_revisions(SOFR, DAY)["provider_id"].tolist() == ["ny_fed", "fred"]

    # Dropping one provider would erase history even when both values were equal.
    replacement = release.model_copy(
        update={
            "release_id": "lost-source",
            "parent_release_id": release.release_id,
            "files": release.files[:1],
        }
    )
    with pytest.raises(ValueError, match="history"):
        ReleaseCatalog(store).publish(FUNDING, replacement)
