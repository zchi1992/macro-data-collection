from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import BaseModel

from asset_data.orchestration.planner import DatasetSchedule, in_release_window


@dataclass(frozen=True)
class DueGroups:
    market: bool
    crypto: bool


class _StreamGroup(BaseModel):
    schedule: dict[str, Any]
    instruments: list[str]


class _Schedules(BaseModel):
    streams: list[_StreamGroup]
    policies: dict[str, dict[str, Any]]


def _document(path: Path) -> _Schedules:
    return _Schedules.model_validate(cast(object, yaml.safe_load(path.read_text(encoding="utf-8"))))


def load_schedules(path: Path) -> list[DatasetSchedule]:
    schedules = [
        DatasetSchedule(**group.schedule, instrument_id=instrument)
        for group in _document(path).streams
        for instrument in group.instruments
    ]
    if len({item.key for item in schedules}) != len(schedules):
        raise ValueError("duplicate schedule stream")
    return schedules


def due_groups(now: datetime, path: Path = Path("config/schedules.yaml")) -> DueGroups:
    """Compatibility for legacy cron invocations using the shared window policies."""
    policies = _document(path).policies

    def active(name: str) -> bool:
        policy = DatasetSchedule(
            provider_id=name,
            dataset_id=name,
            instrument_id=name,
            **policies[name],
        )
        return in_release_window(now, policy)

    return DueGroups(market=active("market"), crypto=active("crypto"))
