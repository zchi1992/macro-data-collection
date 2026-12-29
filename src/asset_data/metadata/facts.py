"""Canonical business content shared by revision detection and history reads."""

import hashlib
import json
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any

from asset_data.domain import VintageSource
from asset_data.metadata.models import DatasetContract


def fact_hash(contract: DatasetContract, record: Mapping[str, object]) -> str:
    """Hash fact content independently of repeat capture time and quality review."""
    excluded = {"quality_status", "quality_flags", "ingested_at"}
    if record.get("vintage_source") == VintageSource.INGESTION_SNAPSHOT:
        excluded.add("available_at")
    content: dict[str, Any] = {}
    for name in contract.fields.keys() - excluded:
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
