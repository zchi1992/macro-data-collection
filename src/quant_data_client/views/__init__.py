"""Project the migration snapshots without consulting a live source registry."""

import json
from typing import Any

import pandas as pd

from asset_data.metadata.datasets import DatasetView
from asset_data.metadata.manifests import DatasetRelease
from asset_data.metadata.models import DatasetContract
from asset_data.metadata.references import SourceReferences
from asset_data.metadata.registry import shared_field


def _quality_rule_ids(payload: str) -> list[str]:
    """Keep rule IDs in first-seen order, even when several peers trigger one rule."""
    findings = json.loads(payload)
    return list(dict.fromkeys(flag["rule_id"] for flag in findings))


def project(frame: pd.DataFrame, view: DatasetView) -> pd.DataFrame:
    result = pd.DataFrame(index=frame.index)
    for public, source in view.projection.items():
        if source is None:
            result[public] = None
        elif public == "observation_time":
            result[public] = pd.to_datetime(frame[source], utc=True).dt.time
        elif public == "quality_flags":
            result[public] = frame[source].fillna("[]").map(_quality_rule_ids)
        else:
            result[public] = frame[source]
    result.attrs.update(frame.attrs)
    return result


def matching_series(view: DatasetView, references: SourceReferences) -> list[str]:
    return [
        item.instrument_id
        for item in references.instruments
        if item.asset_class == view.asset_class
        and item.instrument_type == view.instrument_type
        and (view.country is None or view.country == item.country)
    ]


def describe(
    name: str, view: DatasetView, release: DatasetRelease, contract: DatasetContract
) -> dict[str, Any]:
    return {
        "dataset_id": name,
        "source_dataset_id": release.dataset_id,
        "release_id": release.release_id,
        "contract_version": contract.version,
        "grain": view.grain,
        "measures": view.measures,
        "time_semantics": (
            "Filter by observation_date. Observation times are UTC when known. "
            "Only an explicit provider publication timestamp populates release_at. "
            "Vintage queries also enforce historical availability."
        ),
        "fields": {
            public: shared_field(public)
            if source is None
            or public in {"observation_date", "observation_time", "release_at", "quality_flags"}
            else contract.fields[source].model_dump()
            for public, source in view.projection.items()
        },
    }
