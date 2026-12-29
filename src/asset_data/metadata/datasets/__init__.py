"""Consumer dataset definitions over the versioned pre-cutover files."""

from dataclasses import dataclass


@dataclass(frozen=True)
class DatasetView:
    source: str
    grain: str
    measures: str
    dimensions: tuple[str, ...]
    asset_class: str
    instrument_type: str
    measure: str | None = None
    country: str | None = None

    @property
    def projection(self) -> dict[str, str | None]:
        """Map public columns to v1 inputs. Missing source fields remain null."""
        bars = self.source == "market_bars"
        columns: dict[str, str | None] = {
            "instrument_id": "instrument_id",
            "observation_date": "session_date" if bars else "observation_date",
            "observation_time": "bar_time_utc" if bars else None,
            **{key: key for key in self.dimensions},
        }
        if self.measure:
            columns[self.measure] = "value"
            columns["unit"] = "unit"
        return {
            **columns,
            "provider": "provider_id",
            "provider_code": "provider_symbol",
            "release_at": None if bars else "release_at",
            "ingested_at": "ingested_at",
            "quality_flags": "quality_flags",
        }
