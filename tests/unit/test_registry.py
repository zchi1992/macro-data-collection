from pathlib import Path

from asset_data.registry.loader import load_registry


def test_configured_instrument_coverage() -> None:
    registry = load_registry(Path("config"))
    assert len(registry.instruments) == 58
    assert len({item.instrument_id for item in registry.instruments}) == 58
    assert sum(item.availability_status == "verified" for item in registry.instruments) == 13
    assert registry.mapping_for("RATE_US_TSY_10Y").provider_id == "us_treasury"
    assert registry.mapping_for("RATE_US_SOFR").provider_id == "ny_fed"


def test_registry_version_is_stable() -> None:
    first = load_registry(Path("config"))
    second = load_registry(Path("config"))
    assert first.version == second.version
