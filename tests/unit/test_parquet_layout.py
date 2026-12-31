from datetime import date
from decimal import Decimal

from test_release_catalog import make_rate

from asset_data.metadata.registry import DatasetRegistry
from asset_data.storage.catalog import DatasetRelease, ReleaseCatalog
from asset_data.storage.object_store import MemoryObjectStore
from asset_data.storage.parquet import read_records, write_partitions


def test_layout_change_preserves_pinned_release_and_bounds():
    store = MemoryObjectStore()
    catalog = ReleaseCatalog(store)
    contract = DatasetRegistry().get_dataset("us_overnight_rates", 2)
    records = [make_rate(date(2026, month, 1)) for month in [1, 2]]
    monthly = contract.partition.model_copy(update={"layout": "year_month"})
    first = write_partitions(store, contract.model_copy(update={"partition": monthly}), records)
    assert len(first) == 2
    assert "/year=2026/month=01/" in first[0].key
    assert first[0].min_date == first[0].max_date == date(2026, 1, 1)
    catalog.publish(
        "us_overnight_rates",
        DatasetRelease(
            contract_version=2,
            dataset_id="us_overnight_rates",
            release_id="monthly",
            files=first,
        ),
    )
    layout = contract.partition.model_copy(update={"layout": "unpartitioned"})
    later = write_partitions(store, contract.model_copy(update={"partition": layout}), records)
    assert len(later) == 1
    assert later[0].key == f"standard/us_overnight_rates/schema=v2/{later[0].sha256}.parquet"
    catalog.publish(
        "us_overnight_rates",
        DatasetRelease(
            contract_version=2,
            dataset_id="us_overnight_rates",
            release_id="compact",
            parent_release_id="monthly",
            files=later,
        ),
    )
    expected = [{"observation_date": date(2026, month, 1)} for month in [1, 2]]
    for pin in ["monthly", "compact"]:
        rows = [
            row
            for file in catalog.resolve("us_overnight_rates", pin).files
            for row in read_records(store, file, ["observation_date"])
        ]
        assert rows == expected


def test_small_observations_are_unpartitioned():
    store = MemoryObjectStore()
    row = make_rate(date(2026, 1, 1))
    files = write_partitions(store, DatasetRegistry().get_dataset("us_overnight_rates", 2), [row])
    assert files[0].key == f"standard/us_overnight_rates/schema=v2/{files[0].sha256}.parquet"
    assert read_records(store, files[0], ["rate_pct", "quality_flags"]) == [
        {"rate_pct": Decimal("3.68"), "quality_flags": []},
    ]


def test_units_belong_to_measures_independently_of_column_order():
    from asset_data.metadata.models import DatasetDefinition

    definition = DatasetRegistry().get_dataset("us_overnight_rates", 2).model_dump()
    definition["fields"] = {
        "volume": {"type": "decimal", "unit": "USD"},
        **definition["fields"],
    }
    contract = DatasetDefinition.model_validate(definition)
    store = MemoryObjectStore()
    row = make_rate(date(2026, 1, 1)) | {"volume": Decimal("2000")}
    (part,) = write_partitions(store, contract, [row])
    (record,) = read_records(store, part)
    assert contract.fields["volume"].unit == "USD"
    assert contract.fields["rate_pct"].unit == "percent"
    assert record["volume"] == 2000 and record["rate_pct"] == Decimal("3.68")
    assert "unit" not in record
