"""Canonical business content shared by revision detection and history reads."""

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

from asset_data.domain import VintageSource
from asset_data.metadata.models import DatasetDefinition


def fact_hash(contract: DatasetDefinition, record: Mapping[str, object]) -> str:
    """Hash fact content independently of repeat capture time and quality review."""
    excluded = {"quality_flags", "ingested_at"}
    content: dict[str, Any] = {}
    for name in contract.source_fields.keys() - excluded:
        value = record.get(name)
        if isinstance(value, Decimal):
            integral, _, fraction = format(value, "f").partition(".")
            fraction = fraction.rstrip("0")
            value = (integral + "." + fraction if fraction else integral) if value else "0"
        elif isinstance(value, date):
            value = value.isoformat()
        content[name] = value
    data = json.dumps(content, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def history_row(definition: DatasetDefinition, row: Mapping[str, Any]) -> dict[str, Any]:
    """Reconstruct SQL-compatible aliases and availability from the pinned rate data."""
    vintage = row.get("provider_vintage_date")
    return {
        **row,
        "provider_id": row["provider"],
        "provider_symbol": row["provider_code"],
        "value": row[definition.measure],
        "unit": definition.fields[definition.measure].unit,
        "quality_status": "warning" if row["quality_flags"] else "valid",
        "frequency": "daily",
        "available_at": (
            datetime.combine(vintage, time.min, tzinfo=UTC) if vintage else row["ingested_at"]
        ),
        "vintage_source": (
            VintageSource.PROVIDER.value if vintage else VintageSource.INGESTION_SNAPSHOT.value
        ),
    }
