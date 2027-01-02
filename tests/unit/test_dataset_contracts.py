from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from asset_data.adapters.base import ProviderSchemaError
from asset_data.adapters.coinbase import CoinbaseAdapter
from asset_data.adapters.ecb import EcbAdapter
from asset_data.adapters.fred import FredAdapter
from asset_data.adapters.ny_fed import NyFedAdapter
from asset_data.adapters.treasury import TreasuryAdapter
from asset_data.metadata.facts import fact_hash
from asset_data.metadata.registry import DatasetRegistry
from asset_data.process.normalize import standardize_record
from asset_data.registry.loader import load_registry
from asset_data.validate.contracts import validate_record


class FixtureClient:
    def __init__(self, filename: str, replacements=()) -> None:
        self.content = (Path("tests/fixtures") / filename).read_bytes()
        for old, new in replacements:
            self.content = self.content.replace(old, new)

    def get(self, url, *, params):
        return httpx.Response(200, content=self.content, request=httpx.Request("GET", url))


def fetch(adapter, instrument_id):
    registry = load_registry(Path("config"))
    return adapter.fetch_history(
        registry.mapping_for(instrument_id, adapter.provider_id),
        registry.instrument(instrument_id),
        date(2026, 6, 30),
        date(2026, 7, 2),
    )


def test_ecb_mapping_preserves_quote_direction() -> None:
    batch = fetch(EcbAdapter(client=FixtureClient("ecb_exr.csv")), "FX_EURUSD")
    assert batch.records[0].unit == "USD_per_EUR"
    with pytest.raises(ValueError, match="not admitted"):
        standardize_record(
            DatasetRegistry().get_dataset("us_overnight_rates", 2),
            batch.records[0],
            ingested_at=batch.raw.fetched_at,
        )


@pytest.mark.parametrize(
    "old,new",
    [
        (b"USD per EUR", b"EUR per USD"),
        (b"D.USD.EUR.SP00.A", b"D.EUR.USD.SP00.A"),
        (b",D,USD,EUR", b",M,USD,EUR"),
    ],
)
def test_conflicting_ecb_source_dimensions_retain_raw(old, new) -> None:
    client = FixtureClient("ecb_exr.csv", [(old, new)])
    with pytest.raises(ProviderSchemaError) as caught:
        fetch(EcbAdapter(client=client), "FX_EURUSD")
    assert caught.value.raw_response.content == client.content


def test_treasury_coordinates_and_missing_tenor() -> None:
    adapter = TreasuryAdapter(client=FixtureClient("treasury_yield_curve.xml"))
    batch = fetch(adapter, "RATE_US_TSY_10Y")
    contract = DatasetRegistry().get_dataset("us_treasury_par_yield_curve", 2)
    row = standardize_record(contract, batch.records[0], ingested_at=batch.raw.fetched_at)
    assert (row["tenor"], row["yield_pct"]) == ("10Y", Decimal("4.25"))
    assert "curve_id" not in row and "unit" not in row
    assert contract.fields["yield_pct"].unit == "percent"
    wrong_unit = batch.records[0].model_copy(update={"unit": "basis_points"})
    with pytest.raises(ValueError, match="unit"):
        standardize_record(contract, wrong_unit, ingested_at=batch.raw.fetched_at)
    assert fetch(adapter, "RATE_US_TSY_2Y").records == []


def test_legacy_candles_are_not_admitted_to_rate_datasets() -> None:
    adapter = CoinbaseAdapter(client=FixtureClient("coinbase_candles.json"))
    for instrument_id in ("CRYPTO_BTCUSD", "CRYPTO_ETHUSD"):
        batch = fetch(adapter, instrument_id)
        assert batch.records[0].close == Decimal("108")
        with pytest.raises(ValueError, match="rate observations"):
            standardize_record(
                DatasetRegistry().get_dataset("us_overnight_rates", 2),
                batch.records[0],
                ingested_at=batch.raw.fetched_at,
            )


def test_snapshots_ignore_refetch_time_but_preserve_changed_values() -> None:
    batch = fetch(NyFedAdapter(client=FixtureClient("ny_fed_rates.json")), "RATE_US_SOFR")
    contract = DatasetRegistry().get_dataset("us_overnight_rates", 2)
    first = standardize_record(contract, batch.records[0], ingested_at=batch.raw.fetched_at)
    assert first["rate_pct"] == Decimal("3.68")
    later = batch.raw.fetched_at + timedelta(days=1)
    repeated = first | {"ingested_at": later, "rate_pct": Decimal("3.680")}
    correction = repeated | {"rate_pct": Decimal("3.69")}
    history = {fact_hash(contract, r): r["rate_pct"] for r in [first, repeated, correction]}
    assert list(history.values()) == [Decimal("3.68"), Decimal("3.69")]
    with pytest.raises(ValueError, match="unit"):
        validate_record(contract, first | {"unit": "basis_points"})
    with pytest.raises(ValueError, match="frequency"):
        validate_record(contract, first | {"frequency": "monthly"})


def test_official_fred_vintages_and_incremental_snapshot() -> None:
    adapter = FredAdapter("test", client=FixtureClient("fred_observations.json"))
    contract = DatasetRegistry().get_dataset("us_overnight_rates", 2)
    batch = fetch(adapter, "RATE_US_SOFR")
    rows = [
        standardize_record(contract, r, ingested_at=batch.raw.fetched_at) for r in batch.records
    ]
    assert [row["provider_vintage_date"] for row in rows] == [date(2026, 7, 1), date(2026, 7, 15)]
    assert [row["rate_pct"] for row in rows] == [Decimal("3.50"), Decimal("3.55")]
    adapter.include_vintages = False
    batch = fetch(adapter, "RATE_US_SOFR")
    snapshot = standardize_record(contract, batch.records[0], ingested_at=batch.raw.fetched_at)
    assert snapshot["provider_vintage_date"] is None
    assert snapshot["ingested_at"] == batch.raw.fetched_at


def test_unregistered_contracts_are_rejected() -> None:
    for dataset_id, version in [("template", 1), ("series_observations", 2), ("../other", 1)]:
        with pytest.raises(ValueError):
            DatasetRegistry().get_dataset(dataset_id, version)


def test_scalar_rejects_unsubstantiated_publication_time() -> None:
    batch = fetch(NyFedAdapter(client=FixtureClient("ny_fed_rates.json")), "RATE_US_SOFR")
    contract = DatasetRegistry().get_dataset("us_overnight_rates", 2)
    row = standardize_record(contract, batch.records[0], ingested_at=batch.raw.fetched_at)
    with pytest.raises(ValueError, match="release_at"):
        validate_record(contract, row | {"release_at": datetime(2026, 7, 1, tzinfo=UTC)})
