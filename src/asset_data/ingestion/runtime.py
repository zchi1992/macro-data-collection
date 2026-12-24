from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import httpx

from asset_data.contracts import DatasetContract, fact_hash, load_contract, standardize_record
from asset_data.domain import MarketBar, QualityStatus, SeriesObservation
from asset_data.ingestion.freshness import SourceAttempt, SourceFreshness
from asset_data.ingestion.revisions import ReleaseWindow, Row
from asset_data.ingestion.sources import ApiInput, Evidence, FileInput, period_of, read_source
from asset_data.quality import QualityEngine, load_quality_rules
from asset_data.registry.loader import load_registry
from asset_data.settings import Settings
from asset_data.storage.catalog import DatasetRelease, ReleaseCatalog, SourceOutcome
from asset_data.storage.object_store import ObjectStore, WriteConflict, key_segment
from asset_data.storage.parquet import read_records, write_partitions
from asset_data.storage.writes import write_immutable

if TYPE_CHECKING:
    from asset_data.orchestration.planner import PlannedJob

__all__ = ["ApiInput", "CollectionRunner", "FileInput", "IngestionFailed"]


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
        self.catalog = ReleaseCatalog(store)
        self.settings = settings
        self.registry = load_registry(settings.config_root)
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
                [ApiInput(job.provider_id, job.instrument_id)],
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

    def ingest(
        self,
        dataset_id: str,
        sources: Sequence[ApiInput | FileInput],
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
        contract = load_contract(dataset_id, 1, config_root=self.settings.config_root)
        rows: dict[str, list[dict[str, Any]]] = {}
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
            details: dict[str, Any] = dict(
                status="success",
                source=provider,
                dataset=dataset_id,
                period_start=start.isoformat(),
                target_period=end.isoformat(),
                instrument_id=source.instrument_id if isinstance(source, ApiInput) else None,
                instruments=[source.instrument_id]
                if isinstance(source, ApiInput)
                else sorted(set(source.mapping.symbols.values())),
                run_id=run_id,
                attempted_at=(now if self.fixture else datetime.now(UTC)).isoformat(),
                rows_received=0,
                rows_inserted=0,
                contract_version=1,
                mapping_version=evidence.mapping_version,
                registry_version=self.registry.version,
            )
            if isinstance(source, FileInput):
                details["mapping_sha256"] = hashlib.sha256(
                    json.dumps(source.mapping.model_dump(mode="json"), sort_keys=True).encode()
                ).hexdigest()
            try:
                records, missing = read_source(
                    source,
                    evidence,
                    self.registry,
                    self.settings,
                    start,
                    end,
                    now,
                    dataset_id,
                    1,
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
                if evidence.captured_at is None:
                    raise ValueError("Raw evidence missing for parsed records")
                rows[provider] = self._validated(contract, records, evidence.captured_at)
                details.update(
                    last_success_at=evidence.captured_at,
                    missing_ranges=[d.isoformat() for d in missing],
                    instruments=sorted({r.instrument_id for r in records}),
                )
            except Exception as error:
                # The evidence is durable even when parsing, admission or validation fails.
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
            previous_outcomes = previous.outcomes if previous else {}
            committed = (
                row
                for file in (previous.files if previous else [])
                if rows and file.max_date >= start and file.min_date <= end
                for row in read_records(self.store, file)
            )
            repeated_rows = (
                row
                for file in [*(previous.repeated_files if previous else []), *pending_repeats]
                if rows and file.max_date >= start and file.min_date <= end
                for row in read_records(self.store, file)
            )
            window = ReleaseWindow(contract, committed, rows.values(), repeated_rows)
            reviewed = dict(outcomes)
            changed: dict[str, list[Row]] = {}
            repeated: list[Row] = []
            for provider, batch in rows.items():
                try:
                    updates, duplicates = window.changes(batch, self.quality, self.registry)
                except ValueError as error:
                    reviewed[provider] = outcomes[provider].model_copy(
                        update={
                            "status": "failed",
                            "error_class": type(error).__name__,
                            "error_message": str(error),
                            "last_success_at": None,
                            "missing_ranges": [f"{start}/{end}"],
                        }
                    )
                    continue
                changed[provider] = updates
                repeated.extend(duplicates)
                reviewed[provider] = outcomes[provider].model_copy(
                    update={
                        "rows_inserted": len(updates),
                        "quality_warnings": sum(r["quality_status"] == "warning" for r in updates),
                    }
                )
            health.record_failures(reviewed)
            combined = health.merge(previous_outcomes, reviewed)
            if not changed:
                report_key = self._save_report(run_id, dataset_id, combined)
                raise IngestionFailed(combined, report_key)
            report_key = self._save_report(run_id, dataset_id, combined)
            receipts = write_partitions(self.store, contract, repeated, registry=self.registry)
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
            registry_key = f"catalog/registry/{self.registry.version}.json"
            write_immutable(self.store, registry_key, self.registry.model_dump_json().encode())
            additions = [r for updates in changed.values() for r in updates]
            files = list(previous.files) if previous else []
            if additions:
                files.extend(
                    write_partitions(self.store, contract, additions, registry=self.registry)
                )
            release = DatasetRelease(
                dataset_id=dataset_id,
                release_id=uuid4().hex,
                contract_version=1,
                parent_release_id=previous.release_id if previous else None,
                files=files,
                repeated_files=receipts,
                source_runs=list(
                    dict.fromkeys([*(previous.source_runs if previous else []), run_id])
                ),
                task_keys=[task_key] if task_key else [],
                quality_report={"report_key": report_key},
                outcomes=combined,
                created_at=now if self.fixture else datetime.now(UTC),
                registry_key=registry_key,
            )
            try:
                self.catalog.publish(dataset_id, release, expected_etag=etag)
            except WriteConflict:
                continue
            return release
        raise WriteConflict(f"Concurrent publication did not settle for {dataset_id}")

    def _validated(
        self, contract: DatasetContract, records: list[MarketBar | SeriesObservation], now: datetime
    ) -> list[dict[str, Any]]:
        # Collapse identical source rows before duplicate-key quality checks. Conflicting
        # rows with the same key and official vintage must fail the entire source batch.
        unique: dict[str, MarketBar | SeriesObservation] = {}
        for record in records:
            row = standardize_record(contract, record, ingested_at=now, registry=self.registry)
            unique.setdefault(fact_hash(contract, row), record)
        by_instrument: dict[str, list[MarketBar | SeriesObservation]] = defaultdict(list)
        for record in unique.values():
            by_instrument[record.instrument_id].append(record)
        for instrument_id, group in by_instrument.items():
            instrument = self.registry.instrument(instrument_id)
            self.quality.evaluate_market(
                [r for r in group if isinstance(r, MarketBar)],
                asset_class=instrument.asset_class,
                timezone=instrument.timezone,
                contract_type=instrument.contract_type,
            )
            self.quality.evaluate_series(
                [r for r in group if isinstance(r, SeriesObservation)],
                asset_class=instrument.asset_class,
            )
        if any(r.quality_status == QualityStatus.QUARANTINED for r in unique.values()):
            raise ValueError(
                "Source batch failed quality checks: "
                + ", ".join(
                    sorted({flag.rule_id for r in unique.values() for flag in r.quality_flags})
                )
            )
        return [
            standardize_record(contract, r, ingested_at=now, registry=self.registry)
            for r in unique.values()
        ]

    def _save_report(self, run_id: str, dataset_id: str, outcomes: dict[str, SourceOutcome]) -> str:
        report_key = f"ops/runs/{run_id}/{dataset_id}/{uuid4().hex}.json"
        document = {source: result.model_dump(mode="json") for source, result in outcomes.items()}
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
