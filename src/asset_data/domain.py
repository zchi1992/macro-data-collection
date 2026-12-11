from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class QualityStatus(StrEnum):
    VALID = "valid"
    WARNING = "warning"
    QUARANTINED = "quarantined"
    STALE = "stale"
    MISSING = "missing"
    UNAVAILABLE = "unavailable"


class VintageSource(StrEnum):
    PROVIDER = "provider"
    INGESTION_SNAPSHOT = "ingestion_snapshot"
    NONE = "none"


class RawResponse(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    provider_id: str
    dataset: str
    request_params: dict[str, Any]
    content: bytes
    http_status: int
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    content_type: str | None = None
    observation_start: date | None = None
    observation_end: date | None = None


class QualityFlag(BaseModel):
    rule_id: str
    severity: str
    message: str
    context: dict[str, Any] = Field(default_factory=dict)


class MarketBar(BaseModel):
    instrument_id: str
    provider_id: str
    provider_symbol: str
    interval: str = "1d"
    session_date: date
    bar_time_utc: datetime
    open: Decimal | None = None
    high: Decimal | None = None
    low: Decimal | None = None
    close: Decimal
    adjusted_close: Decimal | None = None
    settlement: Decimal | None = None
    volume: Decimal | None = None
    currency: str | None = None
    price_type: str = "close"
    adjustment_type: str | None = None
    contract_code: str | None = None
    contract_expiry: date | None = None
    observed_at: datetime | None = None
    quality_status: QualityStatus = QualityStatus.VALID
    quality_flags: list[QualityFlag] = Field(default_factory=lambda: list[QualityFlag]())

    @field_validator("bar_time_utc")
    @classmethod
    def require_aware_bar_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("bar_time_utc must be timezone-aware")
        return value.astimezone(UTC)

    def record_hash(self) -> str:
        return _stable_hash(
            self.model_dump(
                mode="json",
                exclude={"quality_status", "quality_flags", "observed_at"},
            )
        )


class SeriesObservation(BaseModel):
    instrument_id: str
    provider_id: str
    provider_symbol: str
    observation_date: date
    value: Decimal
    unit: str
    frequency: str
    release_at: datetime | None = None
    available_at: datetime
    provider_vintage_date: date | None = None
    vintage_source: VintageSource = VintageSource.NONE
    revision_number: int | None = None
    observed_at: datetime | None = None
    quality_status: QualityStatus = QualityStatus.VALID
    quality_flags: list[QualityFlag] = Field(default_factory=lambda: list[QualityFlag]())

    @field_validator("available_at", "release_at", "observed_at")
    @classmethod
    def normalize_timestamps(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("timestamps must be timezone-aware")
        return value.astimezone(UTC)

    def record_hash(self) -> str:
        return _stable_hash(
            self.model_dump(
                mode="json",
                exclude={"quality_status", "quality_flags", "observed_at"},
            )
        )


class MarketBarBatch(BaseModel):
    raw: RawResponse
    records: list[MarketBar]


class SeriesObservationBatch(BaseModel):
    raw: RawResponse
    records: list[SeriesObservation]
    missing_periods: list[date] = Field(default_factory=list[date])


def _stable_hash(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
