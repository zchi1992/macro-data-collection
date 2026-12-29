"""Offline responses explicitly matched to the upstream series they represent."""

from pathlib import Path

import httpx

from asset_data.metadata.references import ProviderSymbolConfig

_FIXTURES = {
    ("ecb", "EXR/D.USD.EUR.SP00.A"): ("ecb_exr.csv", "text/csv"),
    ("fred", "SOFR"): ("fred_observations.json", "application/json"),
    ("fred", "SP500"): ("fred_index_close.json", "application/json"),
    ("coinbase", "BTC-USD"): ("coinbase_candles.json", "application/json"),
    ("ny_fed", "525"): ("ny_fed_rates.json", "application/json"),
    ("us_treasury", "BC_10YEAR"): ("treasury_yield_curve.xml", "application/xml"),
}


def fixture_transport(mapping: ProviderSymbolConfig) -> httpx.MockTransport:
    fixture = _FIXTURES.get((mapping.provider_id, mapping.provider_symbol))
    if fixture is None:
        raise ValueError(f"No {mapping.provider_id} fixture for {mapping.provider_symbol}")
    filename, mime = fixture

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=(Path("tests/fixtures") / filename).read_bytes(),
            headers={"content-type": mime},
        )

    return httpx.MockTransport(respond)
