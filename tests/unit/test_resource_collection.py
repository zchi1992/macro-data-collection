"""Exercise the public resource configuration through scheduled and manual collection."""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from shutil import copytree

import httpx
import pytest
import yaml
from sample_runner import SampleRunner

from asset_data.metadata.providers import load_providers
from asset_data.metadata.registry import CURVE, FUNDING
from asset_data.pipeline.planner import load_schedules
from asset_data.pipeline.runtime import CollectionRunner, ResourceInput
from asset_data.pipeline.sources import replay_source
from asset_data.pipeline.state import Checkpoints, run_schedule
from asset_data.providers.api import fetch_responses
from asset_data.settings import Settings
from asset_data.storage.object_store import MemoryObjectStore
from quant_data_client import QuantDataClient

NOW = datetime(2026, 7, 1, 21, 30, tzinfo=UTC)
DAY = NOW.date()


@pytest.mark.parametrize("complete", [True, False])
def test_one_treasury_request_per_target_and_no_partial_checkpoint(complete):
    requests = []
    filename = "treasury_full_curve.xml" if complete else "treasury_yield_curve.xml"

    def respond(request):
        requests.append(request)
        return httpx.Response(200, content=(Path("tests/fixtures") / filename).read_bytes())

    schedules = [s for s in load_schedules(Path("config/schedules.yaml")) if s.dataset_id == CURVE]
    assert len(schedules) == 1
    store = MemoryObjectStore()
    runner = CollectionRunner(store, Settings(), transport=httpx.MockTransport(respond))
    report = run_schedule(NOW, schedules, store, runner)
    assert len(requests) == 1
    assert dict(requests[0].url.params) == {
        "data": "daily_treasury_yield_curve",
        "field_tdr_date_value": "2026",
    }
    state = Checkpoints(store).load(schedules).streams[schedules[0].key]
    if not complete:
        assert state.checkpoint is None and report.counts == {"failed": 1}
        return
    assert state.checkpoint == DAY
    release = runner.catalog.resolve(CURVE)
    [manifest] = release.outcomes["us_treasury"].raw_manifests
    meta = json.loads(store.get(manifest).body)
    assert meta["raw_key"].startswith("raw/us_treasury/daily_treasury_yield_curve/")
    assert "instrument_id" not in meta
    records, missing = replay_source(store, manifest)
    assert len(records) == 5 and not missing
    frame = QuantDataClient(store).get_dataset(CURVE)
    assert set(frame["tenor"]) == {"3M", "2Y", "5Y", "10Y", "30Y"}
    assert run_schedule(NOW, schedules, store, runner).counts == {"skipped": 1}
    assert len(requests) == 1


def test_fred_endpoint_uses_yaml_and_selects_one_resource_at_a_time(tmp_path):
    root = copytree("config", tmp_path / "config")
    path = root / "providers/fred.yaml"
    path.write_text(path.read_text().replace("limit: 100000", "limit: 500"))
    settings = Settings(config_root=root, fred_api_key="fixture")
    provider = load_providers(root)["fred"]
    requested = []

    def respond(request):
        assert request.url.path == "/fred/series/observations"
        assert request.url.params["limit"] == "500"
        assert request.url.params["file_type"] == "json"
        assert request.url.params["api_key"] == "fixture"
        requested.append(request.url.params["series_id"])
        return httpx.Response(200, json={"observations": []})

    def archive(content, when, metadata):
        assert metadata["content_type"] == "application/json"
        assert "api_key" not in metadata["request_params"]

    for resource in ("SOFR", "DGS10"):
        [raw] = fetch_responses(
            provider, resource, settings, DAY, DAY, archive, transport=httpx.MockTransport(respond)
        )
        assert raw.dataset == resource and "api_key" not in raw.request_params
    assert requested == ["SOFR", "DGS10"]


def test_resource_manifest_uses_fred_series_and_replays_from_pinned_mapping():
    store = MemoryObjectStore()
    runner = SampleRunner(store, Settings())
    day = date(2026, 6, 30)
    release = runner.ingest(FUNDING, [ResourceInput("fred", "SOFR")], day, day, "run", NOW)
    [manifest] = release.outcomes["fred"].raw_manifests
    meta = json.loads(store.get(manifest).body)
    assert meta["raw_key"].startswith("raw/fred/SOFR/")
    assert "instrument_id" not in meta and "provider_symbol" not in meta
    # The July 15 correction was still unavailable when this run took place.
    [record], missing = replay_source(store, manifest)
    assert str(record.value) == "3.50" and not missing


@pytest.mark.parametrize("bad", ["format", "duplicate", "placeholder", "credentials", "unknown"])
def test_invalid_endpoint_or_mapping_fails_before_collection(tmp_path, bad):
    root = copytree("config", tmp_path / "config")
    path = root / "providers/fred.yaml"
    doc = yaml.safe_load(path.read_text())
    endpoint = doc["endpoints"]["series_observations"]
    if bad == "format":
        endpoint["response_format"] = "json"
    elif bad == "duplicate":
        endpoint["resources"].append("SOFR")
    elif bad == "placeholder":
        endpoint["params"]["observation_start"] = "{typo}"
    elif bad == "credentials":
        doc["base_url"] = "https://example.org"
    else:
        endpoint["resources"].remove("SOFR")
    path.write_text(yaml.safe_dump(doc))
    with pytest.raises(ValueError):
        load_schedules(root / "schedules.yaml")
