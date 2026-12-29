from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from asset_data.pipeline.planner import (
    DatasetSchedule,
    ScheduleConfig,
    in_release_window,
    load_schedules,
)

__all__ = ["DueGroups", "due_groups", "load_schedules"]


@dataclass(frozen=True)
class DueGroups:
    market: bool
    crypto: bool


def due_groups(now: datetime, path: Path = Path("config/schedules.yaml")) -> DueGroups:
    """Compatibility for legacy cron invocations using the shared window policies."""
    policies = ScheduleConfig.from_yaml(path).policies

    def active(name: str) -> bool:
        policy = DatasetSchedule(
            provider_id=name,
            dataset_id=name,
            instrument_id=name,
            **policies[name],
        )
        return in_release_window(now, policy)

    return DueGroups(market=active("market"), crypto=active("crypto"))
