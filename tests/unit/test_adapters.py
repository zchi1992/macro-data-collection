from datetime import date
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

FIXTURES = Path("tests/fixtures")


class StubHttpClient:
    def __init__(self, content: bytes, content_type: str) -> None:
        self.content = content
        self.content_type = content_type

    def get(self, url: str, *, params: dict[str, object] | None = None) -> httpx.Response:
        request = httpx.Request("GET", url, params=params)
        return httpx.Response(
            200,
            content=self.content,
            headers={"content-type": self.content_type},
            request=request,
        )


def _mapping(instrument_id: str, provider_id: str):
    registry = load_registry(Path("config"))
    return (
        registry.mapping_for(instrument_id, provider_id),
        registry.instrument(instrument_id),
    )


def test_fred_vintages_are_normalized() -> None:
    content = (FIXTURES / "fred_observations.json").read_bytes()
    mapping, instrument = _mapping("RATE_US_SOFR", "fred")
    batch = FredAdapter(
        "test-key", client=StubHttpClient(content, "application/json")
    ).fetch_history(mapping, instrument, date(2026, 6, 1), date(2026, 7, 31))
    assert len(batch.records) == 2
    assert batch.records[0].provider_vintage_date == date(2026, 7, 1)
    assert batch.records[1].value == batch.records[0].value + Decimal("0.05")
    assert "api_key" not in batch.raw.request_params


def test_treasury_xml_is_normalized() -> None:
    content = (FIXTURES / "treasury_yield_curve.xml").read_bytes()
    mapping, instrument = _mapping("RATE_US_TSY_10Y", "us_treasury")
    batch = TreasuryAdapter(client=StubHttpClient(content, "application/xml")).fetch_history(
        mapping, instrument, date(2026, 7, 1), date(2026, 7, 1)
    )
    assert len(batch.records) == 1
    assert str(batch.records[0].value) == "4.25"


def test_legacy_treasury_collector_keeps_cross_year_batches() -> None:
    from asset_data.adapters.base import request_windows

    first, last = date(2025, 12, 31), date(2026, 7, 1)
    assert list(request_windows("us_treasury", first, last)) == [(first, last)]
    mapping, instrument = _mapping("RATE_US_TSY_10Y", "us_treasury")
    content = (FIXTURES / "treasury_yield_curve.xml").read_bytes()
    batch = TreasuryAdapter(client=StubHttpClient(content, "application/xml")).fetch_history(
        mapping, instrument, first, last
    )
    assert batch.raw.request_params["years"] == [2025, 2026]
    assert batch.raw.content == content + b"\n" + content
    assert [record.observation_date for record in batch.records] == [last]


def test_ny_fed_filters_sofr() -> None:
    content = (FIXTURES / "ny_fed_rates.json").read_bytes()
    mapping, instrument = _mapping("RATE_US_SOFR", "ny_fed")
    batch = NyFedAdapter(client=StubHttpClient(content, "application/json")).fetch_history(
        mapping, instrument, date(2026, 7, 1), date(2026, 7, 2)
    )
    assert len(batch.records) == 1
    assert str(batch.records[0].value) == "3.68"


def test_coinbase_candles_are_utc_daily_bars() -> None:
    content = (FIXTURES / "coinbase_candles.json").read_bytes()
    mapping, instrument = _mapping("CRYPTO_BTCUSD", "coinbase")
    batch = CoinbaseAdapter(client=StubHttpClient(content, "application/json")).fetch_history(
        mapping, instrument, date(2026, 7, 1), date(2026, 7, 2)
    )
    assert len(batch.records) == 2
    assert batch.records[0].bar_time_utc.tzinfo is not None
    assert batch.records[0].low <= batch.records[0].close <= batch.records[0].high


def test_ecb_csv_is_normalized() -> None:
    content = (FIXTURES / "ecb_exr.csv").read_bytes()
    mapping, instrument = _mapping("FX_EURUSD", "ecb")
    batch = EcbAdapter(client=StubHttpClient(content, "text/csv")).fetch_history(
        mapping, instrument, date(2026, 7, 1), date(2026, 7, 2)
    )
    assert len(batch.records) == 2
    assert str(batch.records[0].value) == "1.1750"


def test_parser_error_retains_raw_response() -> None:
    mapping, instrument = _mapping("CRYPTO_BTCUSD", "coinbase")
    adapter = CoinbaseAdapter(client=StubHttpClient(b'{"changed": true}', "application/json"))
    with pytest.raises(ProviderSchemaError) as caught:
        adapter.fetch_history(mapping, instrument, date(2026, 7, 1), date(2026, 7, 2))
    assert caught.value.raw_response is not None
    assert caught.value.raw_response.content == b'{"changed": true}'


def test_fred_does_not_echo_request_credentials_in_http_errors(caplog) -> None:
    from asset_data.adapters.base import AdapterError
    from asset_data.adapters.http import ResilientHttpClient

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text=f"Invalid request: {request.url}")

    mapping, instrument = _mapping("RATE_US_SOFR", "fred")
    caplog.set_level("INFO", logger="httpx")
    client = ResilientHttpClient(transport=httpx.MockTransport(respond), attempts=1)
    try:
        with pytest.raises(AdapterError) as caught:
            FredAdapter("example", client=client).fetch_history(
                mapping, instrument, date(2026, 6, 1), date(2026, 7, 31)
            )
        assert "example" not in str(caught.value)
        assert "api_key" not in str(caught.value)
        assert "api_key" not in caplog.text
    finally:
        client.close()
