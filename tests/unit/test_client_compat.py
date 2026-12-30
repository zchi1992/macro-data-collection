import pytest
from sqlalchemy import create_engine, text

from asset_data.storage.object_store import MemoryObjectStore
from asset_data_client import AssetDataClient
from quant_data_client import QuantDataClient


def test_old_client_forwards_object_store_reads_and_warns():
    with pytest.warns(DeprecationWarning, match="QuantDataClient"):
        client = AssetDataClient(MemoryObjectStore())
    assert isinstance(client, QuantDataClient)
    with pytest.raises(FileNotFoundError):
        client.get_dataset("us_overnight_rates")


def test_old_client_keeps_explicit_database_engine_during_rollback():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("ATTACH DATABASE ':memory:' AS read_api"))
        connection.execute(text("CREATE TABLE read_api.v_latest_market(instrument_id text)"))
        connection.execute(text("INSERT INTO read_api.v_latest_market VALUES ('CRYPTO_BTCUSD')"))
    with pytest.warns(DeprecationWarning):
        client = AssetDataClient(engine=engine)
    assert client.get_latest_market()["instrument_id"].tolist() == ["CRYPTO_BTCUSD"]
