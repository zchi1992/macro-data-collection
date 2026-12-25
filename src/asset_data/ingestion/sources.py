from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

from asset_data.adapters import (
    CoinbaseAdapter,
    EcbAdapter,
    FredAdapter,
    NyFedAdapter,
    TreasuryAdapter,
)
from asset_data.adapters.base import ProviderAdapter, request_windows
from asset_data.adapters.http import ResilientHttpClient
from asset_data.domain import MarketBar, SeriesObservation, SeriesObservationBatch
from asset_data.ingestion.file_import import ImportMapping, import_file, parse_file
from asset_data.registry.loader import Registry
from asset_data.settings import Settings
from asset_data.storage.object_store import ObjectStore, raw_key
from asset_data.storage.writes import write_immutable


@dataclass(frozen=True)
class ApiInput:
    provider_id: str
    instrument_id: str


@dataclass(frozen=True)
class FileInput:
    path: Path
    mapping: ImportMapping
    provider_id: str = field(default="wind", init=False)


@dataclass
class Evidence:
    store: ObjectStore
    provider_id: str
    source_dataset: str
    run_id: str
    parser_version: str
    mapping_version: str
    captured_at: datetime | None = None
    keys: list[str] = field(default_factory=list[str])
    manifests: list[str] = field(default_factory=list[str])

    def save(self, content: bytes, when: datetime, metadata: dict[str, Any]) -> None:
        key = raw_key(self.provider_id, self.source_dataset, when, self.run_id, content)
        write_immutable(self.store, key, content)
        evidence = dict(
            metadata,
            source=self.provider_id,
            source_dataset=self.source_dataset,
            run_id=self.run_id,
            raw_key=key,
            sha256=hashlib.sha256(content).hexdigest(),
            fetched_at=when.isoformat(),
            parser_version=self.parser_version,
            mapping_version=self.mapping_version,
        )
        manifest = f"ops/runs/{self.run_id}/raw/{uuid4().hex}.json"
        write_immutable(self.store, manifest, json.dumps(evidence, sort_keys=True).encode())
        self.keys.append(key)
        self.manifests.append(manifest)
        self.captured_at = when


def read_source(
    source: ApiInput | FileInput,
    evidence: Evidence,
    registry: Registry,
    settings: Settings,
    start: date,
    end: date,
    now: datetime,
    dataset_id: str,
    contract_version: int,
    *,
    fixture: bool = False,
    transport: httpx.BaseTransport | None = None,
) -> tuple[list[MarketBar | SeriesObservation], list[date]]:
    if isinstance(source, FileInput):
        raw = import_file(source.path, source.mapping, evidence.run_id)
        captured = now if fixture else datetime.now(UTC)
        evidence.save(
            raw.content, captured, {"filename": raw.name, "content_type": raw.content_type}
        )
        if (source.mapping.dataset_id, source.mapping.contract_version) != (
            dataset_id,
            contract_version,
        ):
            raise ValueError("Import mapping targets a different dataset or contract version")
        records, missing = parse_file(raw, source.mapping, registry, captured)
        return list(records), missing

    mapping = registry.mapping_for(source.instrument_id, source.provider_id)
    instrument = registry.instrument(source.instrument_id)
    if not instrument.enabled or not any(
        p.enabled and p.provider_id == source.provider_id for p in registry.providers
    ):
        raise ValueError("Disabled provider or instrument")
    if (
        mapping.transform_json.get("contract_id"),
        mapping.transform_json.get("contract_version"),
    ) != (dataset_id, contract_version):
        raise ValueError("Provider feed does not have an approved mapping to this contract")
    evidence.source_dataset = mapping.dataset
    provider = source.provider_id
    fixtures = {
        "ecb": ("ecb_exr.csv", "text/csv"),
        "fred": ("fred_observations.json", "application/json"),
        "coinbase": ("coinbase_candles.json", "application/json"),
        "ny_fed": ("ny_fed_rates.json", "application/json"),
        "us_treasury": ("treasury_yield_curve.xml", "application/xml"),
    }

    def response_for_fixture(request: httpx.Request) -> httpx.Response:
        filename, mime = fixtures[provider]
        return httpx.Response(
            200,
            content=(Path("tests/fixtures") / filename).read_bytes(),
            headers={"content-type": mime},
        )

    def archive_response(response: httpx.Response) -> None:
        request = response.request
        params = dict(request.url.params)
        params.pop("api_key", None)
        evidence.save(
            response.read(),
            now if fixture else datetime.now(UTC),
            {
                "http_status": response.status_code,
                "content_type": response.headers.get("content-type"),
                "request_host": request.url.host,
                "request_path": request.url.path,
                "request_params": params,
                "instrument_id": instrument.instrument_id,
                "provider_symbol": mapping.provider_symbol,
                "observation_start": start.isoformat(),
                "observation_end": end.isoformat(),
            },
        )

    client = ResilientHttpClient(
        timeout_seconds=settings.http_timeout_seconds,
        attempts=settings.max_http_attempts,
        transport=httpx.MockTransport(response_for_fixture) if fixture else transport,
        on_response=archive_response,
    )
    try:
        adapters: dict[str, ProviderAdapter] = {
            "ecb": EcbAdapter(client=client),
            "ny_fed": NyFedAdapter(client=client),
            "us_treasury": TreasuryAdapter(client=client),
            "coinbase": CoinbaseAdapter(client=client),
            "fred": FredAdapter("fixture" if fixture else settings.fred_api_key, client=client),
        }
        adapter = adapters[provider]
        evidence.parser_version = adapter.parser_version
        result: list[MarketBar | SeriesObservation] = []
        absent: set[date] = set()
        for first, last in request_windows(provider, start, end):
            batch = adapter.fetch_history(mapping, instrument, first, last)
            result.extend(r for r in batch.records if first <= period_of(r) <= last)
            if isinstance(batch, SeriesObservationBatch):
                absent.update(day for day in batch.missing_periods if first <= day <= last)
        return result, sorted(absent)
    finally:
        client.close()


def period_of(record: MarketBar | SeriesObservation) -> date:
    return record.session_date if isinstance(record, MarketBar) else record.observation_date
