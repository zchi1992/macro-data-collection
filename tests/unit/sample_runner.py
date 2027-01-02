"""Advance the simulated capture clock with each ingestion in a test."""

from datetime import UTC

from asset_data.pipeline.runtime import CollectionRunner
from scripts.verify_r2_pipeline import sample_transport


class SampleRunner(CollectionRunner):
    def __init__(self, store, settings, *, treasury_file="treasury_full_curve.xml"):
        def clock():
            return self._now

        super().__init__(
            store,
            settings.model_copy(update={"fred_api_key": "sample"}),
            clock=clock,
            transport=sample_transport(clock, treasury_file=treasury_file),
        )

    def ingest(self, dataset_id, sources, start, end, run_id, now, *, task_key=None):
        self._now = now.astimezone(UTC)
        return super().ingest(dataset_id, sources, start, end, run_id, now, task_key=task_key)
