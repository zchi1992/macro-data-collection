"""Collect and replay inputs through the same offline parsers."""

from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

from asset_data.domain import MarketBar, RawResponse, SeriesObservation, SeriesObservationBatch
from asset_data.metadata.providers import Provider
from asset_data.metadata.references import ProviderSymbolConfig, SourceReferences
from asset_data.process.parsers import API_PARSERS, wind
from asset_data.providers.api import fetch_responses
from asset_data.providers.files import ImportMapping, RawDatasetBatch, import_file
from asset_data.release.archive import Evidence, read_archive
from asset_data.release.references import read_references, reference_key
from asset_data.settings import Settings
from asset_data.storage.object_store import ObjectStore

type SourceRecords = tuple[list[MarketBar | SeriesObservation], list[date]]


@dataclass(frozen=True)
class ApiInput:
    """Compatibility input for callers requesting one v2 instrument."""

    provider_id: str
    instrument_id: str


@dataclass(frozen=True)
class ResourceInput:
    provider_id: str
    resource_id: str


@dataclass(frozen=True)
class FileInput:
    path: Path
    mapping: ImportMapping
    provider_id: str = field(default="wind", init=False)


def read_source(
    source: ApiInput | ResourceInput | FileInput,
    evidence: Evidence,
    registry: SourceReferences,
    settings: Settings,
    providers: dict[str, Provider],
    start: date,
    end: date,
    now: datetime,
    dataset_id: str,
    contract_version: int,
    *,
    fixture: bool = False,
    transport: httpx.BaseTransport | None = None,
) -> SourceRecords:
    registry_version = registry.version

    def archive(content: bytes, when: datetime, metadata: dict[str, Any]) -> None:
        evidence.save(
            content,
            when,
            dict(
                metadata,
                dataset_id=dataset_id,
                contract_version=contract_version,
                registry_version=registry_version,
            ),
        )

    if isinstance(source, FileInput):
        evidence.parser_version = wind.PARSER_VERSION
        raw = import_file(source.path, source.mapping, evidence.run_id)
        captured = now if fixture else datetime.now(UTC)
        archive(
            raw.content,
            captured,
            {
                "filename": raw.name,
                "content_type": raw.content_type,
                "mapping_sha256": source.mapping.sha256,
                "observation_start": start,
                "observation_end": end,
            },
        )
        if (source.mapping.dataset_id, source.mapping.contract_version) != (
            dataset_id,
            contract_version,
        ):
            raise ValueError("Import mapping targets a different dataset or contract version")
        records, missing = wind.parse_file(raw, source.mapping, registry, captured)
        return list(records), missing

    mappings = approved_mappings(source, registry, dataset_id, contract_version)
    evidence.source_dataset = mappings[0].dataset
    evidence.parser_version = API_PARSERS[source.provider_id].PARSER_VERSION
    result: list[MarketBar | SeriesObservation] = []
    absent: set[date] = set()
    responses = fetch_responses(
        providers[source.provider_id],
        evidence.source_dataset,
        settings,
        start,
        end,
        archive,
        provider_symbol=mappings[0].provider_symbol if isinstance(source, ApiInput) else None,
        fixture_time=now if fixture else None,
        transport=transport,
    )
    with closing(responses):
        for response in responses:
            rows, gaps = _parse_resource(response, mappings, registry)
            result.extend(rows)
            absent.update(gaps)
    return result, sorted(absent)


def input_mappings(
    source: ApiInput | ResourceInput, registry: SourceReferences
) -> list[ProviderSymbolConfig]:
    if isinstance(source, ResourceInput):
        return registry.resource_mappings(source.provider_id, source.resource_id)
    return [registry.mapping_for(source.instrument_id, source.provider_id)]


def approved_mappings(
    source: ApiInput | ResourceInput,
    registry: SourceReferences,
    dataset_id: str,
    contract_version: int,
) -> list[ProviderSymbolConfig]:
    mappings = input_mappings(source, registry)
    if not any(p.enabled and p.provider_id == source.provider_id for p in registry.providers):
        raise ValueError("Disabled provider")
    for mapping in mappings:
        if not registry.instrument(mapping.instrument_id).enabled:
            raise ValueError("Disabled instrument")
        if (
            mapping.transform_json.get("dataset_id"),
            mapping.transform_json.get("version"),
        ) != (dataset_id, contract_version):
            raise ValueError("Provider feed does not have an approved mapping to this contract")
    return mappings


def _parse_resource(
    raw: RawResponse, mappings: list[ProviderSymbolConfig], registry: SourceReferences
) -> SourceRecords:
    records: list[MarketBar | SeriesObservation] = []
    missing: set[date] = set()
    for feed in mappings:
        rows, gaps = _parse_api(raw, feed, registry)
        records.extend(rows)
        missing.update(gaps)
    return records, sorted(missing)


def _parse_api(
    raw: RawResponse,
    mapping: ProviderSymbolConfig,
    registry: SourceReferences,
) -> SourceRecords:
    first, last = raw.observation_start, raw.observation_end
    if first is None or last is None:
        raise ValueError("Missing API observation window")
    batch = API_PARSERS[raw.provider_id].parse(
        raw, mapping, registry.instrument(mapping.instrument_id)
    )
    records = [r for r in batch.records if first <= period_of(r) <= last]
    missing = batch.missing_periods if isinstance(batch, SeriesObservationBatch) else []
    return records, sorted({day for day in missing if first <= day <= last})


def replay_source(
    store: ObjectStore,
    manifest_key: str,
    registry: SourceReferences | None = None,
    *,
    mapping: ImportMapping | None = None,
) -> SourceRecords:
    """Parse one verified capture without HTTP, source files, credentials or publication."""
    manifest, content = read_archive(store, manifest_key)
    if registry is None:
        if not manifest.registry_version:
            raise ValueError("Raw manifest has no source reference version")
        registry = read_references(store, reference_key(manifest.registry_version))
    if manifest.registry_version != registry.version:
        raise ValueError("Replay requires the archived registry version")
    if manifest.source == "wind":
        if mapping is None or not mapping.authorized:
            raise PermissionError("Wind replay requires an authorized import mapping")
        if (
            mapping.sha256 != manifest.mapping_sha256
            or mapping.dataset_id != manifest.dataset_id
            or mapping.contract_version != manifest.contract_version
            or manifest.parser_version != wind.PARSER_VERSION
            or not manifest.filename
            or not manifest.content_type
        ):
            raise ValueError("Wind archive does not match the parser or import mapping")
        batch = RawDatasetBatch(manifest.filename, content, manifest.content_type, manifest.run_id)
        records, missing = wind.parse_file(batch, mapping, registry, manifest.fetched_at)
        return list(records), missing

    if manifest.http_status is None or not 200 <= manifest.http_status < 300:
        raise ValueError("Cannot replay an unsuccessful HTTP response")
    if not manifest.dataset_id or manifest.contract_version is None:
        raise ValueError("Missing API identity in raw manifest")
    # Older manifests describe one column and may use the former FRED endpoint key.
    source = (
        ApiInput(manifest.source, manifest.instrument_id)
        if manifest.instrument_id
        else ResourceInput(manifest.source, manifest.source_dataset)
    )
    feeds = approved_mappings(source, registry, manifest.dataset_id, manifest.contract_version)
    if manifest.provider_symbol is not None:
        feeds = [m for m in feeds if m.provider_symbol == manifest.provider_symbol]
    if (
        not feeds
        or any(m.dataset != manifest.source_dataset for m in feeds)
        or manifest.parser_version != API_PARSERS[manifest.source].PARSER_VERSION
    ):
        raise ValueError("API archive does not match the parser or provider mapping")
    raw = RawResponse(
        provider_id=manifest.source,
        dataset=manifest.source_dataset,
        request_params=manifest.request_params,
        content=content,
        http_status=manifest.http_status,
        fetched_at=manifest.fetched_at,
        content_type=manifest.content_type,
        observation_start=manifest.observation_start,
        observation_end=manifest.observation_end,
    )
    return _parse_resource(raw, feeds, registry)


def period_of(record: MarketBar | SeriesObservation) -> date:
    return record.session_date if isinstance(record, MarketBar) else record.observation_date
