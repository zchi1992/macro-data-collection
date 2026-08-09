from __future__ import annotations

from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field

from asset_data.domain import (
    MarketBar,
    QualityFlag,
    QualityStatus,
    SeriesObservation,
)


class QualityRule(BaseModel):
    model_config = ConfigDict(extra="allow")

    rule_id: str
    applies_to: list[str]
    severity: Literal["warning", "error"]
    action: Literal["flag", "quarantine"]
    enabled: bool = True
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    allow_instruments: list[str] = Field(default_factory=lambda: list[str]())
    threshold_by_asset: dict[str, Decimal] = Field(default_factory=lambda: dict[str, Decimal]())

    def applies(self, asset_class: str) -> bool:
        return self.enabled and ("*" in self.applies_to or asset_class in self.applies_to)


def load_quality_rules(path: Path) -> list[QualityRule]:
    with path.open("r", encoding="utf-8") as handle:
        document = yaml.safe_load(handle)
    return [QualityRule.model_validate(item) for item in document["rules"]]


class QualityEngine:
    def __init__(self, rules: list[QualityRule]) -> None:
        self.rules = {rule.rule_id: rule for rule in rules}

    def evaluate_market(
        self,
        records: list[MarketBar],
        *,
        asset_class: str,
        timezone: str = "UTC",
        contract_type: str | None = None,
    ) -> list[QualityFlag]:
        all_flags: list[QualityFlag] = []
        duplicate_keys = Counter(
            (
                record.instrument_id,
                record.provider_id,
                record.interval,
                record.session_date,
                record.price_type,
                record.adjustment_type,
            )
            for record in records
        )
        ordered = sorted(records, key=lambda item: (item.instrument_id, item.session_date))
        previous_by_instrument: dict[str, MarketBar] = {}
        for record in ordered:
            flags: list[QualityFlag] = []
            rule = self.rules.get("ohlc_consistency")
            if rule and rule.applies(asset_class) and not _valid_ohlc(record):
                flags.append(_flag(rule, "OHLC values are inconsistent"))
            rule = self.rules.get("positive_market_price")
            if (
                rule
                and rule.applies(asset_class)
                and record.instrument_id not in rule.allow_instruments
                and any(
                    value is not None and value <= 0
                    for value in (
                        record.open,
                        record.high,
                        record.low,
                        record.close,
                        record.adjusted_close,
                        record.settlement,
                    )
                )
            ):
                flags.append(_flag(rule, "Market price must be positive"))
            rule = self.rules.get("non_negative_volume")
            if (
                rule
                and rule.applies(asset_class)
                and record.volume is not None
                and record.volume < 0
            ):
                flags.append(_flag(rule, "Volume must be non-negative"))
            duplicate_rule = self.rules.get("duplicate_business_key")
            key = (
                record.instrument_id,
                record.provider_id,
                record.interval,
                record.session_date,
                record.price_type,
                record.adjustment_type,
            )
            if duplicate_rule and duplicate_rule.applies(asset_class) and duplicate_keys[key] > 1:
                flags.append(_flag(duplicate_rule, "Duplicate market business key"))
            alignment_rule = self.rules.get("timestamp_session_alignment")
            if alignment_rule and alignment_rule.applies(asset_class):
                local_date = record.bar_time_utc.astimezone(ZoneInfo(timezone)).date()
                if asset_class == "crypto" and local_date != record.session_date:
                    flags.append(
                        _flag(
                            alignment_rule,
                            "UTC crypto bar timestamp does not match session_date",
                            {"timestamp_date": local_date.isoformat()},
                        )
                    )
            previous = previous_by_instrument.get(record.instrument_id)
            jump_rule = self.rules.get("abnormal_daily_jump")
            if previous and jump_rule and jump_rule.applies(asset_class) and previous.close != 0:
                change = abs(record.close / previous.close - 1)
                threshold = jump_rule.threshold_by_asset.get(asset_class)
                if threshold is not None and change > threshold:
                    flags.append(
                        _flag(
                            jump_rule,
                            "Close-to-close move exceeds configured threshold",
                            {
                                "change": str(change),
                                "threshold": str(threshold),
                                "previous_date": previous.session_date.isoformat(),
                            },
                        )
                    )
            gap_rule = self.rules.get("missing_crypto_day")
            if (
                previous
                and gap_rule
                and gap_rule.applies(asset_class)
                and (record.session_date - previous.session_date).days > 1
            ):
                flags.append(
                    _flag(
                        gap_rule,
                        "Crypto daily series has missing UTC dates",
                        {
                            "previous_date": previous.session_date.isoformat(),
                            "missing_days": (record.session_date - previous.session_date).days - 1,
                        },
                    )
                )
            roll_rule = self.rules.get("continuous_futures_roll")
            if (
                previous
                and contract_type == "continuous"
                and roll_rule
                and roll_rule.applies(asset_class)
                and previous.contract_code
                and record.contract_code
                and previous.contract_code != record.contract_code
            ):
                flags.append(
                    _flag(
                        roll_rule,
                        "Continuous future contract changed",
                        {
                            "from_contract": previous.contract_code,
                            "to_contract": record.contract_code,
                        },
                    )
                )
            adjustment_rule = self.rules.get("adjustment_metadata")
            if (
                adjustment_rule
                and adjustment_rule.applies(asset_class)
                and record.adjusted_close is not None
                and not record.adjustment_type
            ):
                flags.append(
                    _flag(
                        adjustment_rule,
                        "adjusted_close is present without adjustment_type",
                    )
                )
            _apply_flags(record, flags, self.rules)
            all_flags.extend(flags)
            previous_by_instrument[record.instrument_id] = record
        return all_flags

    def evaluate_series(
        self, records: list[SeriesObservation], *, asset_class: str
    ) -> list[QualityFlag]:
        all_flags: list[QualityFlag] = []
        duplicate_keys = Counter(
            (record.instrument_id, record.provider_id, record.observation_date)
            for record in records
        )
        range_rule_id = {
            "rate": "rate_range",
            "credit": "credit_spread_range",
            "fx": "fx_range",
        }.get(asset_class)
        for record in records:
            flags: list[QualityFlag] = []
            rule = self.rules.get(range_rule_id) if range_rule_id else None
            if rule and rule.applies(asset_class):
                if rule.minimum is not None and record.value < rule.minimum:
                    flags.append(
                        _flag(rule, "Value is below configured range", {"value": str(record.value)})
                    )
                if rule.maximum is not None and record.value > rule.maximum:
                    flags.append(
                        _flag(rule, "Value is above configured range", {"value": str(record.value)})
                    )
            duplicate_rule = self.rules.get("duplicate_business_key")
            key = (record.instrument_id, record.provider_id, record.observation_date)
            if duplicate_rule and duplicate_rule.applies(asset_class) and duplicate_keys[key] > 1:
                # Multiple official vintages for the same date are intentional.
                vintage_dates = {
                    item.provider_vintage_date
                    for item in records
                    if (
                        item.instrument_id,
                        item.provider_id,
                        item.observation_date,
                    )
                    == key
                }
                if len(vintage_dates) <= 1:
                    flags.append(_flag(duplicate_rule, "Duplicate series business key"))
            _apply_flags(record, flags, self.rules)
            all_flags.extend(flags)
        return all_flags

    def evaluate_cross_source(
        self,
        record: SeriesObservation,
        *,
        asset_class: str,
        other_provider: str,
        other_value: Decimal,
    ) -> QualityFlag | None:
        rule = self.rules.get("cross_source_deviation")
        if not rule or not rule.applies(asset_class):
            return None
        threshold = rule.threshold_by_asset.get(asset_class)
        difference = abs(record.value - other_value)
        if threshold is None or difference <= threshold:
            return None
        flag = _flag(
            rule,
            "Value deviates from another current provider",
            {
                "other_provider": other_provider,
                "other_value": str(other_value),
                "absolute_difference": str(difference),
                "threshold": str(threshold),
            },
        )
        _apply_flags(record, [flag], self.rules)
        return flag


def _valid_ohlc(record: MarketBar) -> bool:
    values = [value for value in (record.open, record.high, record.low, record.close) if value]
    if record.high is not None and values and record.high < max(values):
        return False
    return not (record.low is not None and values and record.low > min(values))


def _flag(rule: QualityRule, message: str, context: dict[str, Any] | None = None) -> QualityFlag:
    return QualityFlag(
        rule_id=rule.rule_id,
        severity=rule.severity,
        message=message,
        context=context or {},
    )


def _apply_flags(
    record: MarketBar | SeriesObservation,
    flags: list[QualityFlag],
    rules: dict[str, QualityRule],
) -> None:
    record.quality_flags.extend(flags)
    if any(rules[flag.rule_id].action == "quarantine" for flag in flags):
        record.quality_status = QualityStatus.QUARANTINED
    elif flags and record.quality_status == QualityStatus.VALID:
        record.quality_status = QualityStatus.WARNING
