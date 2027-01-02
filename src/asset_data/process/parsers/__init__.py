"""Offline parsers for provider payloads."""

from asset_data.process.parsers import coinbase, ecb, fred, ny_fed, treasury

API_PARSERS = {
    "coinbase": coinbase,
    "ecb": ecb,
    "fred": fred,
    "ny_fed": ny_fed,
    "us_treasury": treasury,
}
