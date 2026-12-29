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
    def columns(self) -> tuple[str, ...]:
        observation = ("value", "unit") if self.measure else ()
        return (
            "instrument_id",
            *self.dimensions,
            *observation,
            "provider_id",
            "provider_symbol",
            "available_at",
            "ingested_at",
            "vintage_source",
            "quality_status",
            "quality_flags",
        )
