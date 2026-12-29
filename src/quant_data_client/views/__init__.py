"""Project the migration snapshots without consulting a live source registry."""

from typing import Any

from asset_data.metadata.datasets import DatasetView
from asset_data.metadata.manifests import DatasetRelease
from asset_data.metadata.models import DatasetContract
from asset_data.metadata.references import SourceReferences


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
        "time_semantics": contract.time_semantics,
        "fields": {
            view.measure if key == "value" and view.measure else key: contract.fields[
                key
            ].model_dump()
            for key in view.columns
        },
    }
