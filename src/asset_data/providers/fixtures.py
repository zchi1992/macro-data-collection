"""Offline responses explicitly matched to the upstream series they represent."""

import json
from datetime import UTC, datetime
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


def fixture_transport(
    mapping: ProviderSymbolConfig, fixture_time: datetime | None = None
) -> httpx.MockTransport:
    fixture = _FIXTURES.get((mapping.provider_id, mapping.provider_symbol))
    if fixture is None:
        raise ValueError(f"No {mapping.provider_id} fixture for {mapping.provider_symbol}")
    filename, mime = fixture

    def respond(request: httpx.Request) -> httpx.Response:
        content = (Path("tests/fixtures") / filename).read_bytes()
        if mapping.provider_id == "fred" and fixture_time is not None:
            # Simulate the vintages FRED could have returned at the capture time.
            cutoff = fixture_time.astimezone(UTC).date().isoformat()
            document: dict[str, list[dict[str, str]]] = json.loads(content)
            rows = document["observations"]
            available = [row for row in rows if row.get("realtime_start", "") <= cutoff]
            if len(available) != len(rows):
                document["observations"] = available
                return httpx.Response(200, json=document)
        return httpx.Response(200, content=content, headers={"content-type": mime})

    return httpx.MockTransport(respond)
