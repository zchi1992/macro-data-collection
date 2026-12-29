"""Check a whole source batch before admitting any of its rows."""

import json
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from asset_data.domain import MarketBar, SeriesObservation
from asset_data.metadata.facts import fact_hash
from asset_data.metadata.models import DatasetContract
from asset_data.metadata.references import SourceReferences
from asset_data.process.normalize import standardize_record
from asset_data.validate.checks import QualityEngine
from asset_data.validate.contracts import PUBLISHABLE


def quality_findings(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Retain detailed flags and their row identity in the run report."""
    findings: list[dict[str, Any]] = []
    for row in rows:
        if not row.get("quality_flags") or row["quality_flags"] == "[]":
            continue
        date_key = "observation_date" if "observation_date" in row else "session_date"
        findings.append(
            {
                "instrument_id": row["instrument_id"],
                date_key: row[date_key].isoformat(),
                "available_at": row["available_at"].isoformat(),
                "ingested_at": row["ingested_at"].isoformat(),
                "flags": json.loads(row["quality_flags"]),
            }
        )
    return findings


class BatchQualityError(ValueError):
    def __init__(self, rows: Iterable[dict[str, Any]]) -> None:
        self.findings = quality_findings(rows)
        rules = {flag["rule_id"] for item in self.findings for flag in item["flags"]}
        super().__init__("Source batch failed quality checks: " + ", ".join(sorted(rules)))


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
    rows = [
        standardize_record(contract, r, ingested_at=r.observed_at or now, registry=references)
        for r in unique.values()
    ]
    if any(r.quality_status not in PUBLISHABLE for r in unique.values()):
        raise BatchQualityError(rows)
    return rows
