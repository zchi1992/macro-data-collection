from datetime import date
from decimal import Decimal

import pytest
from test_release_catalog import make_rate

from asset_data.metadata.models import DatasetDefinition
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
    prefix = f"standard/us_overnight_rates/schema={contract.schema_id}/"
    assert later[0].key == f"{prefix}{later[0].sha256}.parquet"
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
    contract = DatasetRegistry().get_dataset("us_overnight_rates")
    files = write_partitions(store, contract, [row])
    prefix = f"standard/us_overnight_rates/schema={contract.schema_id}/"
    assert files[0].key == f"{prefix}{files[0].sha256}.parquet"
    assert read_records(store, files[0], ["rate_pct", "quality_flags"]) == [
        {"rate_pct": Decimal("3.68"), "quality_flags": []},
    ]


def test_units_belong_to_measures_independently_of_column_order():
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


def test_schema_hash_uses_resolved_fields_and_excludes_display_and_layout():
    contract = DatasetRegistry().get_dataset("us_overnight_rates")
    data = contract.model_dump()
    data["name"] = "Another display name"
    data["frequency"] = "Daily on New York Fed publication days"
    data["fields"] = dict(reversed(data["fields"].items()))
    del data["fields"]["rate_pct"]["nullable"]
    data["partition"]["layout"] = "year"
    assert DatasetDefinition.model_validate(data).schema_hash == contract.schema_hash
    for attr, value in [("frequency", "monthly"), ("business_key", ["observation_date"])]:
        updated = DatasetDefinition.model_validate(data | {attr: value})
        assert updated.schema_hash != contract.schema_hash
    for attr, value in [("unit", "bps"), ("type", "integer"), ("nullable", False)]:
        field = data["fields"]["observation_time"]
        changed = field | {attr: value}
        fields = data["fields"] | {"observation_time": changed}
        updated = DatasetDefinition.model_validate(data | {"fields": fields})
        assert updated.schema_hash != contract.schema_hash


def test_short_schema_id_collision_blocks_writes():
    store = MemoryObjectStore()
    contract = DatasetRegistry().get_dataset("us_overnight_rates")
    key = f"catalog/{contract.dataset_id}/schemas/{contract.schema_id}.sha256"
    store.put(key, (contract.schema_id + "0" * 56).encode())
    with pytest.raises(ValueError, match="Schema ID collision"):
        write_partitions(store, contract, [make_rate(date(2026, 1, 1))])
