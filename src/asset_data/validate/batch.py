"""Check a whole source batch before admitting any of its rows."""

from collections import defaultdict
from datetime import datetime
from typing import Any

from asset_data.domain import MarketBar, SeriesObservation
from asset_data.metadata.facts import fact_hash
from asset_data.metadata.models import DatasetContract
from asset_data.metadata.references import SourceReferences
from asset_data.process.normalize import standardize_record
from asset_data.validate.checks import QualityEngine
from asset_data.validate.contracts import PUBLISHABLE


def validate_batch(
    contract: DatasetContract,
    records: list[MarketBar | SeriesObservation],
    now: datetime,
    references: SourceReferences,
    quality: QualityEngine,
) -> list[dict[str, Any]]:
    # Collapse identical source rows before duplicate-key quality checks. Conflicting
    # rows with the same key and official vintage must fail the entire source batch.
    unique: dict[str, MarketBar | SeriesObservation] = {}
    for record in records:
        row = standardize_record(
            contract, record, ingested_at=record.observed_at or now, registry=references
        )
        unique.setdefault(fact_hash(contract, row), record)
    by_instrument: dict[str, list[MarketBar | SeriesObservation]] = defaultdict(list)
    for record in unique.values():
        by_instrument[record.instrument_id].append(record)
    for instrument_id, group in by_instrument.items():
        instrument = references.instrument(instrument_id)
        quality.evaluate_market(
            [r for r in group if isinstance(r, MarketBar)],
            asset_class=instrument.asset_class,
            timezone=instrument.timezone,
            contract_type=instrument.contract_type,
        )
        quality.evaluate_series(
            [r for r in group if isinstance(r, SeriesObservation)],
            asset_class=instrument.asset_class,
        )
    if any(r.quality_status not in PUBLISHABLE for r in unique.values()):
        raise ValueError(
            "Source batch failed quality checks: "
            + ", ".join(sorted({flag.rule_id for r in unique.values() for flag in r.quality_flags}))
        )
    return [
        standardize_record(contract, r, ingested_at=r.observed_at or now, registry=references)
        for r in unique.values()
    ]
