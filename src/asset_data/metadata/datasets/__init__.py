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
    def projection(self) -> dict[str, str]:
        """Map v1 file columns to the names exposed by the dataset view."""
        columns = {"instrument_id": "instrument_id", **{key: key for key in self.dimensions}}
        if self.measure:
            columns.update(value=self.measure, unit="unit")
        return {
            **columns,
            "provider_id": "provider",
            "provider_symbol": "provider_symbol",
            "available_at": "available_at",
            "ingested_at": "ingested_at",
            "vintage_source": "vintage_source",
            "quality_status": "quality_status",
            "quality_flags": "quality_flags",
        }
