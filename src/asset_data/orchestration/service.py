from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from threading import Semaphore
from uuid import UUID, uuid4

from asset_data.adapters import AdapterError, AuthenticationError, ProviderAdapter
from asset_data.adapters.base import ProviderSchemaError
from asset_data.domain import MarketBarBatch, RawResponse, SeriesObservationBatch
from asset_data.observability import get_logger
from asset_data.quality import QualityEngine
from asset_data.registry.loader import Registry
from asset_data.storage.database import Repository
from asset_data.storage.raw import LocalRawStore


@dataclass
class ItemOutcome:
    instrument_id: str
    provider_id: str
    status: str
    rows_received: int = 0
    rows_inserted: int = 0
    rows_updated: int = 0
    error: str | None = None
    failure_kind: str | None = None


@dataclass
class RunOutcome:
    run_id: UUID
    status: str
    items: list[ItemOutcome] = field(default_factory=lambda: list[ItemOutcome]())

    @property
    def success_count(self) -> int:
        return sum(item.status == "success" for item in self.items)

    @property
    def failure_count(self) -> int:
        return sum(item.status in {"failed", "quality_failed"} for item in self.items)

    @property
    def quality_failure_count(self) -> int:
        return sum(item.status == "quality_failed" for item in self.items)


class CollectionService:
    def __init__(
        self,
        *,
        repository: Repository,
        raw_store: LocalRawStore,
        registry: Registry,
        quality_engine: QualityEngine,
        adapters: dict[str, ProviderAdapter],
        max_workers: int = 4,
    ) -> None:
        self.repository = repository
        self.raw_store = raw_store
        self.registry = registry
        self.quality_engine = quality_engine
        self.adapters = adapters
        self.max_workers = max_workers
        self.provider_locks = {provider_id: Semaphore(1) for provider_id in adapters}
        self.log = get_logger(component="collection_service")

    def collect(
        self,
        instrument_ids: list[str],
        *,
        start: date,
        end: date,
        run_type: str,
        trigger: str,
    ) -> RunOutcome:
        run_id = self.repository.create_run(
            run_type=run_type,
            requested_as_of=datetime.combine(end, datetime.max.time(), tzinfo=UTC),
            trigger=trigger,
            config_version=self.registry.version,
        )
        outcomes: list[ItemOutcome] = []
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {
                executor.submit(
                    self._collect_instrument,
                    run_id,
                    instrument_id,
                    start,
                    end,
                    run_type == "backfill",
                ): instrument_id
                for instrument_id in instrument_ids
            }
            for future in as_completed(futures):
                instrument_id = futures[future]
                try:
                    outcomes.extend(future.result())
                except Exception as error:  # defensive boundary around worker
                    self.log.exception(
                        "instrument_collection_crashed",
                        run_id=str(run_id),
                        instrument_id=instrument_id,
                    )
                    outcomes.append(
                        ItemOutcome(
                            instrument_id=instrument_id,
                            provider_id="unknown",
                            status="failed",
                            error=f"{type(error).__name__}: {error}",
                            failure_kind="internal",
                        )
                    )
        failures = [item for item in outcomes if item.status == "failed"]
        quality_failures = sum(item.status == "quality_failed" for item in outcomes)
        successes = sum(item.status == "success" for item in outcomes)
        if failures:
            failure_kinds = {item.failure_kind or "internal" for item in failures}
            if successes or quality_failures or len(failure_kinds) > 1:
                status = "partial"
            else:
                status = f"{next(iter(failure_kinds))}_failed"
        elif quality_failures:
            status = "quality_failed"
        else:
            status = "success"
        manifest = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "items": [item.__dict__ for item in outcomes],
        }
        self.repository.finish_run(
            run_id,
            status=status,
            success_count=successes,
            failure_count=len(failures) + quality_failures,
            manifest=manifest,
        )
        return RunOutcome(run_id=run_id, status=status, items=outcomes)

    def _collect_instrument(
        self,
        run_id: UUID,
        instrument_id: str,
        start: date,
        end: date,
        backfill: bool,
    ) -> list[ItemOutcome]:
        instrument = self.registry.instrument(instrument_id)
        try:
            mapping = self.registry.mapping_for(instrument_id)
        except KeyError as error:
            return [
                ItemOutcome(
                    instrument_id=instrument_id,
                    provider_id="unavailable",
                    status="failed",
                    error=str(error),
                    failure_kind="config",
                )
            ]
        adapter = self.adapters.get(mapping.provider_id)
        if adapter is None:
            return [
                ItemOutcome(
                    instrument_id=instrument_id,
                    provider_id=mapping.provider_id,
                    status="failed",
                    error=f"Adapter {mapping.provider_id} is not configured",
                    failure_kind="config",
                )
            ]
        outcomes: list[ItemOutcome] = []
        for chunk_start, chunk_end in _chunks(mapping.provider_id, start, end):
            item_id = self.repository.create_item(
                run_id,
                provider_id=mapping.provider_id,
                dataset=mapping.dataset,
                instrument_id=instrument_id,
                chunk_start=chunk_start,
                chunk_end=chunk_end,
            )
            try:
                with self.provider_locks[mapping.provider_id]:
                    if backfill:
                        batch = adapter.fetch_history(mapping, instrument, chunk_start, chunk_end)
                    else:
                        batch = adapter.fetch_incremental(
                            mapping, instrument, chunk_start, chunk_end
                        )
                outcome = self._persist_batch(
                    run_id=run_id,
                    item_id=item_id,
                    instrument_id=instrument_id,
                    asset_class=instrument.asset_class,
                    parser_version=adapter.parser_version,
                    batch=batch,
                )
                outcomes.append(outcome)
                self.repository.finish_item(
                    item_id,
                    status=outcome.status,
                    rows_received=outcome.rows_received,
                    rows_inserted=outcome.rows_inserted,
                    rows_updated=outcome.rows_updated,
                    latest_observation=chunk_end,
                )
            except Exception as error:
                message = f"{type(error).__name__}: {error}"
                if isinstance(error, ProviderSchemaError) and error.raw_response:
                    try:
                        self._archive_failed_payload(
                            run_id=run_id,
                            parser_version=adapter.parser_version,
                            raw=error.raw_response,
                            error_message=message,
                        )
                    except Exception:
                        self.log.exception(
                            "failed_payload_archive_failed",
                            run_id=str(run_id),
                            item_id=str(item_id),
                            instrument_id=instrument_id,
                        )
                self.log.exception(
                    "collection_item_failed",
                    run_id=str(run_id),
                    item_id=str(item_id),
                    instrument_id=instrument_id,
                    provider=mapping.provider_id,
                )
                self.repository.finish_item(
                    item_id,
                    status="failed",
                    error_type=type(error).__name__,
                    error_message=message[:4000],
                )
                outcomes.append(
                    ItemOutcome(
                        instrument_id=instrument_id,
                        provider_id=mapping.provider_id,
                        status="failed",
                        error=message,
                        failure_kind=(
                            "config"
                            if isinstance(error, AuthenticationError)
                            else "upstream"
                            if isinstance(error, AdapterError)
                            else "internal"
                        ),
                    )
                )
        return outcomes

    def _persist_batch(
        self,
        *,
        run_id: UUID,
        item_id: UUID,
        instrument_id: str,
        asset_class: str,
        parser_version: str,
        batch: MarketBarBatch | SeriesObservationBatch,
    ) -> ItemOutcome:
        payload_id = uuid4()
        stored = self.raw_store.put(payload_id, batch.raw)
        if isinstance(batch, MarketBarBatch):
            instrument = self.registry.instrument(instrument_id)
            issues = self.quality_engine.evaluate_market(
                batch.records,
                asset_class=asset_class,
                timezone=instrument.timezone,
                contract_type=instrument.contract_type,
            )
        else:
            issues = self.quality_engine.evaluate_series(batch.records, asset_class=asset_class)
        with self.repository.transaction() as connection:
            self.repository.advisory_lock(
                connection,
                f"{batch.raw.provider_id}:{batch.raw.dataset}:{instrument_id}",
            )
            if isinstance(batch, SeriesObservationBatch):
                for record in batch.records:
                    for other_provider, other_value in self.repository.current_other_series_values(
                        connection,
                        instrument_id=record.instrument_id,
                        provider_id=record.provider_id,
                        observation_date=record.observation_date,
                    ):
                        cross_source_flag = self.quality_engine.evaluate_cross_source(
                            record,
                            asset_class=asset_class,
                            other_provider=other_provider,
                            other_value=other_value,
                        )
                        if cross_source_flag is not None:
                            issues.append(cross_source_flag)
            self.repository.save_payload_manifest(
                connection,
                payload_id=payload_id,
                run_id=run_id,
                provider_id=batch.raw.provider_id,
                dataset=batch.raw.dataset,
                request_params=batch.raw.request_params,
                http_status=batch.raw.http_status,
                fetched_at=batch.raw.fetched_at,
                observation_start=batch.raw.observation_start,
                observation_end=batch.raw.observation_end,
                stored=stored,
                record_count=len(batch.records),
                parser_version=parser_version,
            )
            if isinstance(batch, MarketBarBatch):
                inserted, updated = self.repository.upsert_market_bars(
                    connection, payload_id=payload_id, records=batch.records
                )
            else:
                inserted, updated = self.repository.upsert_series_observations(
                    connection, payload_id=payload_id, records=batch.records
                )
            self.repository.record_quality_issues(
                connection,
                run_id=run_id,
                item_id=item_id,
                instrument_id=instrument_id,
                provider_id=batch.raw.provider_id,
                issues=issues,
            )
        return ItemOutcome(
            instrument_id=instrument_id,
            provider_id=batch.raw.provider_id,
            status=(
                "quality_failed"
                if any(issue.severity == "error" for issue in issues)
                else "success"
            ),
            rows_received=len(batch.records),
            rows_inserted=inserted,
            rows_updated=updated,
        )

    def _archive_failed_payload(
        self,
        *,
        run_id: UUID,
        parser_version: str,
        raw: RawResponse,
        error_message: str,
    ) -> None:
        payload_id = uuid4()
        stored = self.raw_store.put(payload_id, raw)
        with self.repository.transaction() as connection:
            self.repository.save_payload_manifest(
                connection,
                payload_id=payload_id,
                run_id=run_id,
                provider_id=raw.provider_id,
                dataset=raw.dataset,
                request_params=raw.request_params,
                http_status=raw.http_status,
                fetched_at=raw.fetched_at,
                observation_start=raw.observation_start,
                observation_end=raw.observation_end,
                stored=stored,
                record_count=0,
                parser_version=parser_version,
                status="parse_failed",
                error_message=error_message[:4000],
            )


def _chunks(provider_id: str, start: date, end: date) -> list[tuple[date, date]]:
    days = {
        "coinbase": 299,
        "us_treasury": 365,
        "fred": 365,
        "ecb": 365,
        "ny_fed": 365,
    }.get(provider_id, 365)
    chunks: list[tuple[date, date]] = []
    cursor = start
    while cursor <= end:
        chunk_end = min(cursor + timedelta(days=days - 1), end)
        chunks.append((cursor, chunk_end))
        cursor = chunk_end + timedelta(days=1)
    return chunks
