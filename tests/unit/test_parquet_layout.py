from datetime import UTC, date, datetime
from decimal import Decimal

from test_release_catalog import make_bar

from asset_data.contracts import load_contract
from asset_data.storage.catalog import DatasetRelease, ReleaseCatalog
from asset_data.storage.object_store import MemoryObjectStore
from asset_data.storage.parquet import read_records, write_partitions


def test_layout_change_preserves_pinned_release_and_bounds():
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    contract = load_contract("market_bars", 1)
    records = [make_bar(date(2026, month, 1)) for month in [1, 2]]
    first = write_partitions(store, contract, records)
    assert len(first) == 2
    assert "/year=2026/month=01/" in first[0].key
    assert first[0].min_date == first[0].max_date == date(2026, 1, 1)
    catalog.publish(
        "market_bars",
        DatasetRelease(
            dataset_id="market_bars",
            release_id="monthly",
            files=first,
        ),
    )
    layout = contract.partition.model_copy(update={"layout": "unpartitioned"})
    later = write_partitions(store, contract.model_copy(update={"partition": layout}), records)
    assert len(later) == 1
    assert later[0].key == f"standard/market_bars/schema=v1/{later[0].sha256}.parquet"
    catalog.publish(
        "market_bars",
        DatasetRelease(
            dataset_id="market_bars",
            release_id="compact",
            parent_release_id="monthly",
            files=later,
        ),
    )
    expected = [{"session_date": date(2026, month, 1)} for month in [1, 2]]
    for pin in ["monthly", "compact"]:
        rows = [
            row
            for file in catalog.resolve("market_bars", pin).files
            for row in read_records(store, file, ["session_date"])
        ]
        assert rows == expected


def test_small_observations_are_unpartitioned():
    when = datetime(2026, 12, 1, tzinfo=UTC)
    row = {
        "instrument_id": "FX_EURUSD",
        "provider_id": "ecb",
        "provider_symbol": "EXR/D.USD.EUR.SP00.A",
        "observation_date": date(2026, 1, 1),
        "value": Decimal("1.175"),
        "unit": "USD_per_EUR",
        "frequency": "daily",
        "available_at": when,
        "ingested_at": when,
        "vintage_source": "ingestion_snapshot",
        "quality_status": "valid",
    }
    store = MemoryObjectStore()
    files = write_partitions(store, load_contract("series_observations", 1), [row])
    assert files[0].key == f"standard/series_observations/schema=v1/{files[0].sha256}.parquet"
    assert read_records(store, files[0], ["value", "tenor"]) == [
        {"value": Decimal("1.175"), "tenor": None},
    ]
