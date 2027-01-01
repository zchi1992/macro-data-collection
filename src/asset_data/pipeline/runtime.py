from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from itertools import chain
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import httpx

from asset_data.metadata.manifests import CaptureFile, DatasetRelease, SourceOutcome
from asset_data.metadata.models import DatasetDefinition
from asset_data.metadata.providers import load_providers
from asset_data.metadata.references import load_references
from asset_data.metadata.registry import DatasetRegistry
from asset_data.pipeline.freshness import SourceAttempt, SourceFreshness
from asset_data.pipeline.revisions import ReleaseWindow, Row
from asset_data.pipeline.sources import (
    ApiInput,
    FileInput,
    ResourceInput,
    input_mappings,
    period_of,
    read_source,
)
from asset_data.release.archive import Evidence
from asset_data.release.catalog import ReleaseCatalog
from asset_data.release.publication import build_release
from asset_data.release.references import pin_references
from asset_data.settings import Settings
from asset_data.storage.object_store import ObjectStore, WriteConflict, key_segment
from asset_data.storage.parquet import read_source_records, write_partitions
from asset_data.storage.writes import write_immutable
from asset_data.validate.batch import BatchQualityError, quality_findings, validate_batch
from asset_data.validate.checks import QualityEngine, load_quality_rules

if TYPE_CHECKING:
    from asset_data.pipeline.planner import PlannedJob

__all__ = ["ApiInput", "CollectionRunner", "FileInput", "IngestionFailed", "ResourceInput"]


class IngestionFailed(RuntimeError):
    def __init__(self, outcomes: dict[str, SourceOutcome], report_key: str) -> None:
        super().__init__(f"Collection failed. See {report_key}")
        self.outcomes = outcomes
        self.report_key = report_key


class CollectionRunner:
    def __init__(
        self,
        store: ObjectStore,
        settings: Settings,
        *,
        fixture: bool = False,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.store = store
        self.datasets = DatasetRegistry(settings.config_root)
        self.catalog = ReleaseCatalog(store, self.datasets)
        self.settings = settings
        self.providers = load_providers(settings.config_root)
        self.registry = load_references(settings.config_root, self.providers)
        self.quality = QualityEngine(
            load_quality_rules(settings.config_root / "quality_rules.yaml")
        )
        self.fixture = fixture
        self.transport = transport
        self._cycle_success: set[str] = set()
        self._cycle_failed: dict[str, tuple[str, datetime]] = {}
        self.last_report_key: str | None = None

    def published(self, job: PlannedJob) -> str | None:
        release = self._find_task(self._latest(job.dataset_id), job.task_key)
        return release.release_id if release else None

    def _find_task(self, release: DatasetRelease | None, key: str) -> DatasetRelease | None:
        while release is not None:
            if key in release.task_keys:
                return release
            if not release.parent_release_id:
                break
            release = self.catalog.resolve(release.dataset_id, release.parent_release_id)
        return None

    def collect(self, job: PlannedJob, run_id: str, now: datetime) -> str:
        try:
            release = self.ingest(
                job.dataset_id,
                [ResourceInput(job.provider_id, job.resource_id)],
                job.start,
                job.target_period,
                run_id,
                now,
                task_key=job.task_key,
            )
        except IngestionFailed:
            self._cycle_failed[job.dataset_id] = (run_id, now)
            raise
        self._cycle_success.add(job.dataset_id)
        return release.release_id

    def finalize_cycle(self) -> dict[str, str]:
        """Reflect late failures in datasets which published successfully this cycle."""
        final: dict[str, str] = {}
        for dataset in self._cycle_success & self._cycle_failed.keys():
            run_id, now = self._cycle_failed[dataset]
            health = SourceFreshness(self.store, dataset)
            for _ in range(5):
                parent = self.catalog.resolve(dataset)
                outcomes = health.merge(parent.outcomes, {})
                if outcomes == parent.outcomes:
                    final[dataset] = parent.release_id
                    break
                report_key = self._save_report(run_id, dataset, outcomes)
                child = parent.model_copy(
                    update={
                        "release_id": uuid4().hex,
                        "parent_release_id": parent.release_id,
                        "task_keys": [],
                        "outcomes": outcomes,
                        "created_at": max(parent.created_at, now),
                        "quality_report": {"report_key": report_key},
                        "source_runs": list(dict.fromkeys([*parent.source_runs, run_id])),
                    }
                )
                try:
                    self.catalog.publish(dataset, child)
                except WriteConflict:
                    continue
                final[dataset] = child.release_id
                break
            else:
                raise WriteConflict(f"Concurrent status publication for {dataset}")
        self._cycle_success.clear()
        self._cycle_failed.clear()
        return final

    def _latest(self, dataset_id: str) -> DatasetRelease | None:
        try:
            return self.catalog.resolve(dataset_id)
        except FileNotFoundError:
            return None

    def _contract(
        self, dataset_id: str, sources: Sequence[ApiInput | ResourceInput | FileInput]
    ) -> DatasetDefinition:
        """All contributors to a snapshot must agree on its file schema."""
        versions: set[int] = set()
        for source in sources:
            if isinstance(source, FileInput):
                if source.mapping.dataset_id == dataset_id:
                    versions.add(source.mapping.contract_version)
                continue
            try:
                mappings = input_mappings(source, self.registry)
            except KeyError:
                # read_source records individual failures alongside eligible peers.
                continue
            for mapping in mappings:
                ref = mapping.transform_json
                if ref.get("dataset_id") == dataset_id:
                    version = ref.get("version")
                    if type(version) is not int or version < 1:
                        raise ValueError("Invalid mapped contract version")
                    versions.add(version)
        if len(versions) != 1:
            raise ValueError(f"Expected one admitted contract version for {dataset_id}")
        return self.datasets.get_dataset(dataset_id, versions.pop())

    def ingest(
        self,
        dataset_id: str,
        sources: Sequence[ApiInput | ResourceInput | FileInput],
        start: date,
        end: date,
        run_id: str,
        now: datetime,
        *,
        task_key: str | None = None,
    ) -> DatasetRelease:
        key_segment(run_id)
        if start > end or now.utcoffset() is None:
            raise ValueError("An ordered date range and timezone-aware ingestion time are required")
        now = now.astimezone(UTC)
        if not sources or len({s.provider_id for s in sources}) != len(sources):
            raise ValueError("Provide one input per participating source")
        contract = self._contract(dataset_id, sources)
        pin_references(self.store, self.registry)
        rows: dict[str, list[dict[str, Any]]] = {}
        rejected_findings: dict[str, list[Row]] = {}
        outcomes: dict[str, SourceAttempt] = {}
        for source in sources:
            provider = source.provider_id
            evidence = Evidence(
                self.store,
                provider,
                "manual_export",
                run_id,
                "wind-file-v1",
                source.mapping.version if isinstance(source, FileInput) else self.registry.version,
            )
            if isinstance(source, FileInput):
                ids = sorted(set(source.mapping.symbols.values()))
            elif isinstance(source, ApiInput):
                ids = [source.instrument_id]
            else:
                ids = [m.instrument_id for m in input_mappings(source, self.registry)]
            details: dict[str, Any] = dict(
                status="success",
                source=provider,
                dataset=dataset_id,
                period_start=start.isoformat(),
                target_period=end.isoformat(),
                instrument_id=source.instrument_id if isinstance(source, ApiInput) else None,
                instruments=ids,
                run_id=run_id,
                attempted_at=(now if self.fixture else datetime.now(UTC)).isoformat(),
                rows_received=0,
                rows_inserted=0,
                contract_version=contract.version,
                mapping_version=evidence.mapping_version,
                registry_version=self.registry.version,
            )
            if isinstance(source, FileInput):
                details["mapping_sha256"] = source.mapping.sha256
            try:
                records, missing = read_source(
                    source,
                    evidence,
                    self.registry,
                    self.settings,
                    self.providers,
                    start,
                    end,
                    now,
                    dataset_id,
                    contract.version,
                    fixture=self.fixture,
                    transport=self.transport,
                )
                details["rows_received"] = len(records) + len(missing)
                if any(not start <= period_of(r) <= end for r in records) or any(
                    not start <= day <= end for day in missing
                ):
                    raise ValueError("Export includes periods outside the selected window")
                if not records or (task_key and not any(period_of(r) == end for r in records)):
                    raise ValueError("Provider has no observation for the requested target period")
                if isinstance(source, ResourceInput) and task_key:
                    observed = {r.instrument_id for r in records if period_of(r) == end}
                    if observed != set(ids):
                        raise ValueError("Incomplete resource for target period")
                if evidence.captured_at is None:
                    raise ValueError("Raw evidence missing for parsed records")
                rows[provider] = validate_batch(
                    contract, records, evidence.captured_at, self.registry, self.quality
                )
                details.update(
                    last_success_at=evidence.captured_at,
                    missing_ranges=[d.isoformat() for d in missing],
                    instruments=sorted({r.instrument_id for r in records}),
                )
            except Exception as error:
                # The evidence is durable even when parsing, admission or validation fails.
                if isinstance(error, BatchQualityError):
                    rejected_findings[provider] = error.findings
                message = str(error)
                if self.settings.fred_api_key:
                    message = message.replace(self.settings.fred_api_key, "[redacted]")
                details.update(
                    status="failed",
                    error_class=type(error).__name__,
                    error_message=message[:500],
                    missing_ranges=[f"{start}/{end}"],
                )
            details.update(
                raw_keys=evidence.keys,
                raw_manifests=evidence.manifests,
                parser_version=evidence.parser_version,
            )
            outcomes[provider] = SourceAttempt.model_validate(details)

        health = SourceFreshness(self.store, dataset_id)
        for _ in range(5):
            previous, etag, pending_repeats = self.catalog.capture_state(dataset_id)
            if task_key and (committed := self._find_task(previous, task_key)):
                return committed
            if previous and previous.contract_version != contract.version:
                raise ValueError("Migrate history into an isolated prefix before changing version")
            if previous and self.catalog.contract(previous).schema_hash != contract.schema_hash:
                raise ValueError("Dataset schema changed. Migrate history into an isolated prefix.")
            previous_outcomes = previous.outcomes if previous else {}
            committed = (
                row
                for file in (previous.files if previous else [])
                if rows and file.max_date >= start and file.min_date <= end
                for row in read_source_records(self.store, file)
            )
            repeated_rows = (
                row
                for file in [*(previous.repeated_files if previous else []), *pending_repeats]
                if rows and file.max_date >= start and file.min_date <= end
                for row in read_source_records(self.store, file)
            )
            window = ReleaseWindow(contract, committed, repeated_rows)
            reviewed = dict(outcomes)
            changed: dict[str, list[Row]] = {}
            repeated: list[Row] = []
            accepted, failures = window.review(rows, self.quality, self.registry)
            findings = dict(rejected_findings)
            for provider, error in failures.items():
                if isinstance(error, BatchQualityError):
                    findings[provider] = error.findings
                reviewed[provider] = outcomes[provider].model_copy(
                    update={
                        "status": "failed",
                        "error_class": type(error).__name__,
                        "error_message": str(error),
                        "last_success_at": None,
                        "missing_ranges": [f"{start}/{end}"],
                    }
                )
            for provider, (updates, duplicates) in accepted.items():
                findings[provider] = quality_findings(chain(updates, duplicates))
                for row in chain(updates, duplicates):
                    row.pop("_findings", None)
                changed[provider] = updates
                repeated.extend(duplicates)
                reviewed[provider] = outcomes[provider].model_copy(
                    update={
                        "rows_inserted": len(updates),
                        "quality_warnings": sum(bool(r["quality_flags"]) for r in updates),
                    }
                )
            health.record_failures(reviewed)
            combined = health.merge(previous_outcomes, reviewed)
            # A historical attempt may predate the latest stream status.
            report_key = self._save_report(run_id, dataset_id, reviewed, findings)
            if not changed:
                raise IngestionFailed(dict(reviewed), report_key)
            receipts = [
                CaptureFile(**file.model_dump(), source_run=run_id, report_key=report_key)
                for file in write_partitions(self.store, contract, repeated, registry=self.registry)
            ]
            if (
                previous is not None
                and task_key is None
                and len(sources) == 1
                and isinstance(sources[0], FileInput)
                and not changed["wind"]
                and health.merge(previous.outcomes, {}) == previous.outcomes
                and _same_file_import(previous.outcomes, combined, reviewed["wind"])
            ):
                if etag is None:
                    raise ValueError("Expected a published release pointer")
                try:
                    self.catalog.acknowledge_repeats(previous, etag, receipts)
                except WriteConflict:
                    continue
                return previous
            release = build_release(
                self.store,
                contract,
                self.registry,
                previous,
                additions=[r for updates in changed.values() for r in updates],
                receipts=receipts,
                run_id=run_id,
                task_key=task_key,
                report_key=report_key,
                outcomes=combined,
                created_at=now if self.fixture else datetime.now(UTC),
            )
            try:
                self.catalog.publish(dataset_id, release, expected_etag=etag)
            except WriteConflict:
                continue
            return release
        raise WriteConflict(f"Concurrent publication did not settle for {dataset_id}")

    def _save_report(
        self,
        run_id: str,
        dataset_id: str,
        outcomes: Mapping[str, SourceOutcome],
        findings: Mapping[str, list[Row]] | None = None,
    ) -> str:
        report_key = f"ops/runs/{run_id}/{dataset_id}/{uuid4().hex}.json"
        document = {source: result.model_dump(mode="json") for source, result in outcomes.items()}
        if findings is not None:
            for source, entry in document.items():
                entry["quality_findings"] = findings.get(source, [])
        write_immutable(self.store, report_key, json.dumps(document, sort_keys=True).encode())
        self.last_report_key = report_key
        return report_key


def _same_file_import(
    previous: dict[str, SourceOutcome], current: dict[str, SourceOutcome], attempt: SourceAttempt
) -> bool:
    if previous.keys() != current.keys() or any(
        previous[p] != current[p] for p in current if p != "wind"
    ):
        return False
    prior_streams = previous["wind"].model_dump().get("by_instrument", {})
    fields = (
        "status",
        "period_start",
        "target_period",
        "mapping_sha256",
        "registry_version",
        "contract_version",
        "parser_version",
        "missing_ranges",
        "instruments",
    )
    fresh = attempt.model_dump()
    for instrument in attempt.instruments:
        prior = prior_streams.get(instrument, {})
        if any(prior.get(field) != fresh.get(field) for field in fields):
            return False
        prior_hashes = [k.rsplit("/", 1)[-1] for k in prior.get("raw_keys", [])]
        if prior_hashes != [k.rsplit("/", 1)[-1] for k in fresh["raw_keys"]]:
            return False
    return True
