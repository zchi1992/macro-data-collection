"""Compatibility constructor for releases and the PostgreSQL rollback path."""

import warnings
from typing import Self, overload

from sqlalchemy import Engine

from asset_data.settings import Settings
from asset_data.storage.object_store import ObjectStore
from asset_data_client.legacy import PostgresDataClient
from quant_data_client import QuantDataClient


class AssetDataClient(PostgresDataClient):
    """Open a release reader, or query legacy views when a SQL connection is given."""

    @overload
    def __new__(cls, database_url: str, *, engine: Engine | None = None) -> Self: ...

    @overload
    def __new__(cls, database_url: None = None, *, engine: Engine) -> Self: ...

    @overload
    def __new__(
        cls,
        database_url: ObjectStore | None = None,
        *,
        store: ObjectStore | None = None,
        release_id: str | None = None,
    ) -> QuantDataClient: ...

    # Python calls the inherited SQL initializer only when __new__ returns a SQL client.
    def __new__(  # pyright: ignore[reportInconsistentConstructor]
        cls,
        database_url: str | ObjectStore | None = None,
        *,
        engine: Engine | None = None,
        store: ObjectStore | None = None,
        release_id: str | None = None,
    ) -> Self | QuantDataClient:
        warnings.warn(
            "AssetDataClient is deprecated. Use quant_data_client.QuantDataClient.",
            DeprecationWarning,
            stacklevel=2,
        )
        if isinstance(database_url, str) or engine is not None:
            if (
                store is not None
                or release_id is not None
                or (database_url is not None and not isinstance(database_url, str))
            ):
                raise ValueError("Choose one data source for this client")
            return super().__new__(cls)
        if store is not None and database_url is not None:
            raise ValueError("Object store was supplied twice")
        selected = store if store is not None else database_url
        if selected is None:
            return QuantDataClient.from_settings(Settings(), release_id=release_id)
        return QuantDataClient(selected, release_id=release_id)
