from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from shutil import copytree

import httpx
import pytest
import yaml

from asset_data.metadata.references import load_references
from asset_data.metadata.registry import CURVE, FUNDING
from asset_data.pipeline.planner import load_schedules
from asset_data.pipeline.runtime import ApiInput, CollectionRunner
from asset_data.pipeline.sources import replay_source
from asset_data.registry.loader import load_registry
from asset_data.settings import Settings
from asset_data.storage.object_store import MemoryObjectStore
from quant_data_client import QuantDataClient

DAY = date(2026, 7, 1)
NOW = datetime(2026, 7, 16, tzinfo=UTC)


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "config"
    for name in ("datasets", "mappings", "providers"):
        copytree(Path("config") / name, root / name)
    for name in ("fields", "quality_rules", "schedules"):
        path = Path(f"{name}.yaml")
        (root / path).write_bytes((Path("config") / path).read_bytes())
    return root


def test_current_feeds_are_independent_of_sql_seed(root):
    sources = load_references(root)
    assert len(sources.instruments) == 6
    assert len(sources.mappings) == 7
    assert len(load_schedules(root / "schedules.yaml")) == 3
    assert sources.mapping_for("RATE_US_TSY_10Y").provider_symbol == "BC_10YEAR"
    assert sources.mapping_for("RATE_US_SOFR").provider_id == "ny_fed"
    assert sources.mapping_for("RATE_US_SOFR", "fred").priority == 20
    assert load_registry(root).instrument("FX_EURUSD")
    with pytest.raises(KeyError):
        sources.instrument("FX_EURUSD")
    # The SQL path can still load when the active mappings are unavailable.
    (root / "mappings").rename(root / "inactive")
    assert len(load_registry(root).mappings) == 16
    with pytest.raises(ValueError, match="mapping"):
        load_references(root)


def test_changed_field_names_and_units_are_pinned_for_replay(root):
    path = root / "mappings/rates.yaml"
    data = yaml.safe_load(path.read_text())
    feed = data[FUNDING]["sources"]["ny_fed"]
    feed["fields"] = {"observation_date": "asOf", "rate_pct": "rateBps"}
    feed["units"]["rate_pct"] = "basis_points"
    path.write_text(yaml.safe_dump(data))

    def respond(request):
        assert "eventCodes" not in request.url.params
        return httpx.Response(
            200, json={"refRates": [{"type": "SOFR", "asOf": "2026-07-01", "rateBps": 368}]}
        )

    store = MemoryObjectStore()
    runner = CollectionRunner(
        store, Settings(config_root=root), transport=httpx.MockTransport(respond)
    )
    release = runner.ingest(FUNDING, [ApiInput("ny_fed", "RATE_US_SOFR")], DAY, DAY, "mapped", NOW)
    path.write_text("invalid: {}")
    records, _ = replay_source(store, release.outcomes["ny_fed"].raw_manifests[0])
    assert records[0].value == Decimal("3.68")
    assert records[0].unit == "percent"
    frame = QuantDataClient(store, release_id=release.release_id).get_dataset(FUNDING)
    assert frame["rate_pct"].tolist() == [Decimal("3.68")]


@pytest.mark.parametrize(
    "bad", ["version", "field", "unit", "measure", "ambiguous", "provider", "code"]
)
def test_unknown_or_ambiguous_mappings_fail_closed(root, bad):
    path = root / "mappings/rates.yaml"
    data = yaml.safe_load(path.read_text())
    sources = data[CURVE]["sources"]
    feed = sources["us_treasury"]
    if bad == "version":
        data[CURVE]["version"] = 2
    elif bad == "field":
        feed["fields"] = {"typo": "NEW_DATE"}
    elif bad == "unit":
        feed["units"]["yield_pct"] = "USD"
    elif bad == "measure":
        feed["table"]["value_field"] = "rate_pct"
    elif bad == "ambiguous":
        feed["series"] = {"DGS10": {"tenor": "10Y"}}
    elif bad == "provider":
        sources["unknown"] = sources.pop("us_treasury")
    elif bad == "code":
        feed["table"]["columns"][""] = {"tenor": "20Y"}
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError):
        load_references(root)


def test_repeated_mapping_or_source_code_cannot_shadow_another(root):
    path = root / "mappings/rates.yaml"
    nested = root / "mappings/sub"
    nested.mkdir()
    duplicate = nested / path.name
    duplicate.write_text(path.read_text())
    with pytest.raises(ValueError, match="Duplicate"):
        load_references(root)
    duplicate.write_text(path.read_text().replace("BC_2YEAR", "BC_10YEAR"))
    with pytest.raises(ValueError, match="Duplicate YAML key"):
        load_references(root)


def test_treasury_table_columns_supply_tenor_date_and_rate(root):
    path = root / "mappings/rates.yaml"
    data = yaml.safe_load(path.read_text())
    feed = data[CURVE]["sources"]["us_treasury"]
    feed["fields"]["observation_date"] = "period"
    feed["units"]["yield_pct"] = "fraction"
    feed["table"]["columns"] = {"ten_year": {"tenor": "10Y"}}
    path.write_text(yaml.safe_dump(data))

    def respond(request):
        return httpx.Response(
            200,
            content=(
                b"<feed><properties><period>2026-07-01</period>"
                b"<ten_year>0.0425</ten_year></properties></feed>"
            ),
        )

    store = MemoryObjectStore()
    runner = CollectionRunner(
        store, Settings(config_root=root), transport=httpx.MockTransport(respond)
    )
    release = runner.ingest(
        CURVE, [ApiInput("us_treasury", "RATE_US_TSY_10Y")], DAY, DAY, "curve", NOW
    )
    frame = QuantDataClient(store, release_id=release.release_id).get_dataset(CURVE)
    assert frame[["observation_date", "tenor", "yield_pct"]].values.tolist() == [
        [DAY, "10Y", Decimal("4.25")]
    ]


def test_fred_priority_and_columns_are_selected_from_the_release(root):
    path = root / "mappings/rates.yaml"
    original = path.read_text()
    data = yaml.safe_load(original)
    feed = data[FUNDING]["sources"]["fred"]
    feed["fields"] = {"observation_date": "period", "rate_pct": "fix"}
    feed["priority"] = 0
    path.write_text(yaml.safe_dump(data))

    def respond(request):
        if "series_id" in request.url.params:
            assert request.url.params["series_id"] == "SOFR"
            return httpx.Response(
                200, json={"observations": [{"period": "2026-07-01", "fix": "3.55"}]}
            )
        return httpx.Response(
            200,
            json={
                "refRates": [{"type": "SOFR", "effectiveDate": "2026-07-01", "percentRate": 3.68}]
            },
        )

    store = MemoryObjectStore()
    runner = CollectionRunner(
        store,
        Settings(config_root=root, fred_api_key="fixture"),
        transport=httpx.MockTransport(respond),
    )
    sources = [ApiInput(p, "RATE_US_SOFR") for p in ("fred", "ny_fed")]
    release = runner.ingest(FUNDING, sources, DAY, DAY, "both", NOW)
    assert len(release.files) == 2
    path.write_text(original)
    assert load_references(root).mapping_for("RATE_US_SOFR").provider_id == "ny_fed"
    frame = QuantDataClient(store, release_id=release.release_id).get_dataset(FUNDING)
    assert frame["rate_pct"].tolist() == [Decimal("3.55")]


def test_ny_fed_selects_the_mapped_rate_from_a_mixed_response(root):
    path = root / "mappings/rates.yaml"
    data = yaml.safe_load(path.read_text())
    data[FUNDING]["sources"]["ny_fed"]["series"] = {
        "test": {"instrument_id": "RATE_US_EFFR", "rate_type": "EFFR"}
    }
    path.write_text(yaml.safe_dump(data))

    def respond(request):
        assert "eventCodes" not in request.url.params
        return httpx.Response(200, content=Path("tests/fixtures/ny_fed_rates.json").read_bytes())

    store = MemoryObjectStore()
    runner = CollectionRunner(
        store, Settings(config_root=root), transport=httpx.MockTransport(respond)
    )
    release = runner.ingest(FUNDING, [ApiInput("ny_fed", "RATE_US_EFFR")], DAY, DAY, "effr", NOW)
    frame = QuantDataClient(store, release_id=release.release_id).get_dataset(FUNDING)
    assert frame["rate_pct"].tolist() == [Decimal("3.66")]
