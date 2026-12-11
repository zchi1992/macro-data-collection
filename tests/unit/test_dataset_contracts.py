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
from asset_data.registry.loader import load_registry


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
    from asset_data.contracts import load_contract, standardize_record, validate_record

    batch = fetch(EcbAdapter(client=FixtureClient("ecb_exr.csv")), "FX_EURUSD")
    contract = load_contract("series_observations", 1)
    row = standardize_record(contract, batch.records[0], ingested_at=batch.raw.fetched_at)
    assert (row["observation_date"], row["value"], row["unit"]) == (
        date(2026, 7, 1),
        Decimal("1.1750"),
        "USD_per_EUR",
    )
    with pytest.raises(ValueError, match="unit"):
        validate_record(contract, row | {"unit": "EUR_per_USD"})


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
    from asset_data.contracts import load_contract, standardize_record

    adapter = TreasuryAdapter(client=FixtureClient("treasury_yield_curve.xml"))
    batch = fetch(adapter, "RATE_US_TSY_10Y")
    contract = load_contract("series_observations", 1)
    row = standardize_record(contract, batch.records[0], ingested_at=batch.raw.fetched_at)
    assert (row["curve_id"], row["tenor"], row["value"], row["unit"]) == (
        "US_TREASURY_PAR",
        "10Y",
        Decimal("4.25"),
        "percent",
    )
    assert fetch(adapter, "RATE_US_TSY_2Y").records == []


def test_coinbase_coordinate_and_compatible_second_instrument() -> None:
    from asset_data.contracts import load_contract, standardize_record, validate_record

    contract = load_contract("market_bars", 1)
    adapter = CoinbaseAdapter(client=FixtureClient("coinbase_candles.json"))
    for instrument_id in ("CRYPTO_BTCUSD", "CRYPTO_ETHUSD"):
        batch = fetch(adapter, instrument_id)
        row = standardize_record(contract, batch.records[0], ingested_at=batch.raw.fetched_at)
        assert (row["open"], row["close"], row["volume"]) == (
            Decimal("102"),
            Decimal("108"),
            Decimal("1234.5"),
        )
        assert (row["venue"], row["interval"], row["bar_time_utc"]) == (
            "coinbase",
            "1d",
            datetime(2026, 7, 1, tzinfo=UTC),
        )
        with pytest.raises(ValueError):
            validate_record(contract, row | {"bar_time_utc": datetime(2026, 7, 1, 1, tzinfo=UTC)})


def test_snapshots_ignore_refetch_time_but_preserve_changed_values() -> None:
    from asset_data.contracts import fact_hash, load_contract, standardize_record, validate_record

    batch = fetch(NyFedAdapter(client=FixtureClient("ny_fed_rates.json")), "RATE_US_SOFR")
    contract = load_contract("series_observations", 1)
    first = standardize_record(contract, batch.records[0], ingested_at=batch.raw.fetched_at)
    assert first["value"] == Decimal("3.68")
    later = batch.raw.fetched_at + timedelta(days=1)
    repeated = first | {"available_at": later, "ingested_at": later, "value": Decimal("3.680")}
    correction = repeated | {"value": Decimal("3.69")}
    history = {fact_hash(contract, r): r["value"] for r in [first, repeated, correction]}
    assert list(history.values()) == [Decimal("3.68"), Decimal("3.69")]
    with pytest.raises(ValueError, match="snapshot"):
        validate_record(contract, first | {"available_at": first["available_at"] - timedelta(1)})
    with pytest.raises(ValueError, match="frequency"):
        validate_record(contract, first | {"frequency": "monthly"})


def test_official_fred_vintages_and_incremental_snapshot() -> None:
    from asset_data.contracts import load_contract, standardize_record

    adapter = FredAdapter("test", client=FixtureClient("fred_observations.json"))
    contract = load_contract("series_observations", 1)
    batch = fetch(adapter, "RATE_US_SOFR")
    rows = [
        standardize_record(contract, r, ingested_at=batch.raw.fetched_at) for r in batch.records
    ]
    assert [row["provider_vintage_date"] for row in rows] == [date(2026, 7, 1), date(2026, 7, 15)]
    assert [row["value"] for row in rows] == [Decimal("3.50"), Decimal("3.55")]
    adapter.include_vintages = False
    batch = fetch(adapter, "RATE_US_SOFR")
    snapshot = standardize_record(contract, batch.records[0], ingested_at=batch.raw.fetched_at)
    assert snapshot["vintage_source"] == "ingestion_snapshot"
    assert snapshot["available_at"] == batch.raw.fetched_at


def test_close_only_index_preserves_published_price_basis() -> None:
    from asset_data.contracts import load_contract, standardize_record

    batch = fetch(FredAdapter("test", client=FixtureClient("fred_index_close.json")), "EQ_US_SP500")
    row = standardize_record(
        load_contract("series_observations", 1), batch.records[0], ingested_at=batch.raw.fetched_at
    )
    assert (row["value"], row["unit"], row["price_basis"], row["adjusted_value"]) == (
        Decimal("5200.25"),
        "index_points",
        "published_price_index",
        None,
    )


def test_unregistered_contracts_are_rejected() -> None:
    from asset_data.contracts import load_contract

    for dataset_id, version in [("template", 1), ("series_observations", 2), ("../other", 1)]:
        with pytest.raises(ValueError):
            load_contract(dataset_id, version)


def test_completed_candle_cannot_be_available_before_interval_end() -> None:
    from asset_data.contracts import load_contract, standardize_record

    batch = fetch(CoinbaseAdapter(client=FixtureClient("coinbase_candles.json")), "CRYPTO_BTCUSD")
    with pytest.raises(ValueError, match="interval end"):
        standardize_record(
            load_contract("market_bars", 1),
            batch.records[0],
            ingested_at=datetime(2026, 7, 1, 15, tzinfo=UTC),
        )


def test_scalar_rejects_unsubstantiated_publication_time() -> None:
    from asset_data.contracts import load_contract, standardize_record, validate_record

    batch = fetch(EcbAdapter(client=FixtureClient("ecb_exr.csv")), "FX_EURUSD")
    contract = load_contract("series_observations", 1)
    row = standardize_record(contract, batch.records[0], ingested_at=batch.raw.fetched_at)
    with pytest.raises(ValueError, match="release_at"):
        validate_record(contract, row | {"release_at": datetime(2026, 7, 1, tzinfo=UTC)})
