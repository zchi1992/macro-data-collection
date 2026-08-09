from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from asset_data.domain import RawResponse
from asset_data.storage.raw import LocalRawStore


def test_raw_store_round_trip_and_no_overwrite(tmp_path: Path) -> None:
    store = LocalRawStore(tmp_path)
    response = RawResponse(
        provider_id="test",
        dataset="sample",
        request_params={"symbol": "x"},
        content=b'{"value": 1}',
        http_status=200,
        fetched_at=datetime(2026, 7, 30, tzinfo=UTC),
    )
    payload_id = uuid4()
    stored = store.put(payload_id, response)
    assert store.read(stored.storage_uri) == response.content
    assert stored.sha256 == "e1d70a18cc129fcc812ebbe309bc5197df6ffa2228c77a4a7b98653ec5605354"
    with pytest.raises(FileExistsError):
        store.put(payload_id, response)
