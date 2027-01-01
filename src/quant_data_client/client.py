from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime, time
from functools import cache
from pathlib import Path
from typing import Any, Literal

import pandas as pd

from asset_data.metadata.facts import fact_hash, history_row
from asset_data.metadata.manifests import DatasetRelease, SourceOutcome
from asset_data.metadata.models import DatasetDefinition
from asset_data.metadata.references import SourceReferences
from asset_data.metadata.registry import DatasetRegistry, read_document
from asset_data.release.catalog import ReleaseReader
from asset_data.settings import Settings
from asset_data.storage.object_store import ObjectStore, S3ObjectStore
from asset_data.storage.parquet import read_source_records
from quant_data_client.compat import LEGACY_COLUMNS

type Row = dict[str, Any]
type View = Literal["history", "latest", "revisions"]


@cache
def _dataset_names() -> dict[str, str]:
    """Only metadata display needs the reader notes, bundled with installed wheels."""
    path = Path(__file__).with_name("descriptions.yaml")
    if not path.is_file():
        path = Path(__file__).resolve().parents[2] / "docs/datasets/descriptions.yaml"
    if not path.is_file():
        return {}
    entries = read_document(path)["datasets"]
    return {key: entry["name"] for key, entry in entries.items()}


class QuantDataClient:
    """Read immutable release files using dataset-scoped release IDs."""

    def __init__(self, store: ObjectStore, *, release_id: str | None = None) -> None:
        self.store = store
        self.catalog = ReleaseReader(store)
        self.release_id = release_id
        self.datasets = DatasetRegistry()

    @classmethod
    def from_settings(cls, settings: Settings, *, release_id: str | None = None) -> QuantDataClient:
        return cls(S3ObjectStore.from_settings(settings), release_id=release_id)

    def list_datasets(self) -> list[str]:
        """List only datasets published under the selected release ID or current heads."""
        return [release.dataset_id for release in self._releases()]

    def _resolve(self, dataset_id: str, version: int | None) -> DatasetRelease:
        if dataset_id not in self.datasets.list_datasets():
            raise KeyError(dataset_id)
        release = self.catalog.resolve(dataset_id, self.release_id)
        if version is not None and (
            type(version) is not int or version != release.contract_version
        ):
            raise ValueError(
                f"{dataset_id} release {release.release_id} has version "
                f"{release.contract_version}, requested {version}"
            )
        return release

    def _releases(self) -> list[DatasetRelease]:
        releases: list[DatasetRelease] = []
        for dataset_id in self.datasets.list_datasets():
            try:
                release = self.catalog.resolve(dataset_id, self.release_id)
            except FileNotFoundError:
                continue
            # Discovery and instrument queries must also validate the pinned definition.
            self.catalog.contract(release)
            releases.append(release)
        if self.release_id is not None and not releases:
            raise FileNotFoundError(f"Unknown release: {self.release_id}")
        return releases

    def _references(self, release: DatasetRelease) -> SourceReferences:
        """A snapshot can also contain SQL-only instruments and other datasets."""
        snapshot = self.catalog.references(release)
        mappings = [
            mapping
            for mapping in snapshot.mappings
            if mapping.transform_json.get("dataset_id") == release.dataset_id
            and mapping.transform_json.get("version") == release.contract_version
        ]
        ids = {mapping.instrument_id for mapping in mappings}
        return SourceReferences(
            providers=snapshot.providers,
            instruments=[item for item in snapshot.instruments if item.instrument_id in ids],
            mappings=mappings,
        )

    def describe_dataset(self, dataset_id: str, *, version: int | None = None) -> dict[str, Any]:
        release = self._resolve(dataset_id, version)
        definition = self.catalog.contract(release)
        return {
            **definition.model_dump(),
            "name": definition.legacy_name or _dataset_names().get(dataset_id, dataset_id),
            "schema_hash": definition.schema_hash,
            "schema_id": definition.schema_id,
            "release_id": release.release_id,
            "contract_version": release.contract_version,
        }

    def get_dataset(
        self,
        dataset_id: str,
        *,
        version: int | None = None,
        start: date | None = None,
        end: date | None = None,
        vintage: date | None = None,
    ) -> pd.DataFrame:
        """Read native public fields from one release, optionally as of a UTC day."""
        release = self._resolve(dataset_id, version)
        definition = self.catalog.contract(release)
        columns = list(definition.fields)
        rows = self._query(
            release, self._references(release), None, start, end, "history", vintage, columns
        )
        frame = pd.DataFrame(rows, columns=columns)
        frame.attrs.update(_identity(release), version=definition.version)
        return frame

    def get_series_history(
        self,
        instrument_ids: Sequence[str],
        start: date,
        end: date,
        vintage: date | None = None,
        *,
        columns: Sequence[str] | None = None,
    ) -> pd.DataFrame:
        return self._series(instrument_ids, start, end, "history", vintage, columns)

    def get_series_revisions(
        self, instrument_id: str, observation_date: date, *, columns: Sequence[str] | None = None
    ) -> pd.DataFrame:
        return self._series(
            [instrument_id], observation_date, observation_date, "revisions", None, columns
        )

    def get_latest_series(
        self, instrument_ids: Sequence[str] | None = None, *, columns: Sequence[str] | None = None
    ) -> pd.DataFrame:
        return self._series(instrument_ids, None, None, "latest", None, columns)

    def _series(
        self,
        instrument_ids: Sequence[str] | None,
        start: date | None,
        end: date | None,
        view: View,
        vintage: date | None,
        columns: Sequence[str] | None,
    ) -> pd.DataFrame:
        output = [*LEGACY_COLUMNS["series"], "provider", "provider_priority"]
        if view != "revisions":
            output.append("vintage_rank" if vintage else "source_rank")
        if view == "latest":
            output.append("latest_rank")
        if columns is not None:
            if unknown := set(columns).difference(output):
                raise ValueError(f"Unknown series columns: {sorted(unknown)}")
            output = list(columns)

        releases = self._releases()
        rows: list[Row] = []
        for release in releases:
            references = self._references(release)
            providers = {p.provider_id: p.name for p in references.providers}
            selected = self._query(
                release, references, instrument_ids, start, end, view, vintage, output
            )
            for row in selected:
                row["provider"] = providers.get(row["provider_id"], row["provider_id"])
            rows.extend(selected)
        frame = pd.DataFrame(rows, columns=output)
        if len(releases) == 1:
            frame.attrs.update(_identity(releases[0]))
        else:
            frame.attrs["releases"] = {r.dataset_id: r.release_id for r in releases}
        return frame

    def list_instruments(
        self,
        *,
        asset_class: str | None = None,
        availability_status: str | None = None,
        enabled_only: bool = True,
    ) -> pd.DataFrame:
        releases = self._releases()
        rows: list[Row] = []
        for release in releases:
            registry = self._references(release)
            for item in registry.instruments:
                if (
                    (enabled_only and not item.enabled)
                    or (asset_class and item.asset_class != asset_class)
                    or (availability_status and item.availability_status != availability_status)
                ):
                    continue
                row = item.model_dump()
                try:
                    mapping = registry.mapping_for(item.instrument_id)
                except KeyError:
                    pass
                else:
                    row.update(
                        default_provider_id=mapping.provider_id,
                        default_provider_symbol=mapping.provider_symbol,
                        default_dataset=mapping.dataset,
                    )
                rows.append(row)
        columns = [
            *LEGACY_COLUMNS["instruments"],
            "default_provider_id",
            "default_provider_symbol",
            "default_dataset",
        ]
        frame = pd.DataFrame(rows, columns=columns)
        frame.attrs["releases"] = {r.dataset_id: r.release_id for r in releases}
        return frame

    def get_freshness(self, instrument_ids: Sequence[str] | None = None) -> pd.DataFrame:
        releases = self._releases()
        results: dict[str, Row] = {}
        selected = set(instrument_ids) if instrument_ids is not None else None
        now = datetime.now(UTC)
        for release in releases:
            registry = self._references(release)
            as_of = release.created_at if self.release_id else now
            configs = {
                item.instrument_id: item
                for item in registry.instruments
                if selected is None or item.instrument_id in selected
            }
            history = self._query(release, registry, list(configs), None, None, "history", None, [])
            by_instrument: defaultdict[str, list[Row]] = defaultdict(list)
            for row in history:
                by_instrument[row["instrument_id"]].append(row)
            for identifier, config in configs.items():
                observations = by_instrument[identifier]
                latest = max((r["observation_date"] for r in observations), default=None)
                status = "missing"
                if config.availability_status == "unavailable":
                    status = "unavailable"
                elif latest is not None:
                    days = (as_of.astimezone(UTC).date() - latest).days
                    threshold = config.metadata_json.get("freshness_max_calendar_days", 5)
                    status = "stale" if days > threshold else "valid"
                results[identifier] = {
                    "instrument_id": identifier,
                    "asset_class": config.asset_class,
                    "frequency": config.frequency,
                    "latest_observation_date": latest,
                    "latest_ingested_at": max(
                        (r["ingested_at"] for r in observations), default=None
                    ),
                    "freshness_status": status,
                    "source_outcomes": _outcomes(release, registry, identifier, observations),
                }
        columns = [
            "instrument_id",
            "asset_class",
            "frequency",
            "latest_observation_date",
            "latest_ingested_at",
            "freshness_status",
            "source_outcomes",
        ]
        frame = pd.DataFrame([results[key] for key in sorted(results)], columns=columns)
        frame.attrs["releases"] = {r.dataset_id: r.release_id for r in releases}
        return frame

    def _query(
        self,
        release: DatasetRelease,
        registry: SourceReferences,
        instrument_ids: Sequence[str] | None,
        start: date | None,
        end: date | None,
        view: View,
        vintage: date | None,
        output: list[str],
    ) -> list[Row]:
        contract = self.catalog.contract(release)
        date_field = contract.partition.date_field
        ids = set(instrument_ids) if instrument_ids is not None else None
        if ids is not None and not any(item.instrument_id in ids for item in registry.instruments):
            return []
        groups: defaultdict[tuple[Any, ...], list[Row]] = defaultdict(list)
        for file in release.files:
            if (start and file.max_date < start) or (end and file.min_date > end):
                continue
            for row in read_source_records(self.store, file):
                day = row[date_field]
                if (
                    (ids is not None and row["instrument_id"] not in ids)
                    or (start and day < start)
                    or (end and day > end)
                ):
                    continue
                key = tuple(row[name] for name in contract.source_key)
                groups[key].append(history_row(contract, row))
        cutoff = datetime.combine(vintage, time.max, tzinfo=UTC) if vintage else None
        eligible: list[Row] = []
        for versions in groups.values():
            candidates = _versions(versions, contract, output, cutoff)
            for row in candidates if view == "revisions" else candidates[-1:]:
                row["provider_priority"] = _priority(registry, row, date_field)
                eligible.append(row)
        if view == "revisions":
            return sorted(
                eligible,
                key=lambda r: (
                    r["provider_priority"],
                    r.get("provider_vintage_date") or date.max,
                    r["version_no"],
                ),
            )
        return _rank_sources(eligible, contract, date_field, view, bool(vintage))


def _identity(release: DatasetRelease) -> Row:
    return {
        "dataset_id": release.dataset_id,
        "release_id": release.release_id,
        "contract_version": release.contract_version,
    }


def _outcomes(
    release: DatasetRelease, registry: SourceReferences, identifier: str, observations: list[Row]
) -> dict[str, Row]:
    sources = {
        m.provider_id for m in registry.mappings if m.enabled and m.instrument_id == identifier
    }
    sources.update(row["provider_id"] for row in observations)
    results: dict[str, Row] = {}
    for source, outcome in release.outcomes.items():
        report = outcome.model_dump()
        per_instrument = report.pop("by_instrument", {})
        if per_instrument:
            if identifier in per_instrument:
                results[source] = SourceOutcome.model_validate(
                    per_instrument[identifier]
                ).model_dump()
        elif report.get("instrument_id") == identifier or (
            not report.get("instrument_id") and source in sources
        ):
            results[source] = report
    return results


def _versions(
    rows: list[Row], contract: DatasetDefinition, output: list[str], cutoff: datetime | None
) -> list[Row]:
    rows.sort(key=lambda r: (r["ingested_at"], r["available_at"]))
    seen_vintages: set[date] = set()
    current: Row | None = None
    visible: list[Row] = []
    for row in rows:
        official = row.get("provider_vintage_date")
        known_at = row["available_at"]
        # A correction to the same official vintage first becomes known on ingestion.
        if not official or official in seen_vintages:
            known_at = max(known_at, row["ingested_at"])
        if official:
            seen_vintages.add(official)
        if cutoff and (known_at > cutoff or (official and official > cutoff.date())):
            continue
        if "record_hash" in output:
            row["record_hash"] = fact_hash(contract, row)
        # A late backfill of an older official vintage never displaces a newer observation.
        supersedes = current is None or row["available_at"] >= current["available_at"]
        row.update(
            version_no=len(visible) + 1,
            valid_from=row["ingested_at"],
            valid_to=None if supersedes else row["ingested_at"],
            is_current=supersedes,
        )
        if supersedes:
            if current is not None:
                current.update(is_current=False, valid_to=row["ingested_at"])
            current = row
        if "quality_flags_json" in output:
            row["quality_flags_json"] = row["quality_flags"]
        visible.append(row)
    return sorted(visible, key=lambda r: (r["available_at"], r["ingested_at"]))


def _priority(registry: SourceReferences, row: Row, date_field: str) -> int:
    day = row[date_field]
    return min(
        (
            m.priority
            for m in registry.mappings
            if m.enabled
            and m.instrument_id == row["instrument_id"]
            and m.provider_id == row["provider_id"]
            and m.provider_symbol == row["provider_symbol"]
            and (m.valid_from is None or date.fromisoformat(str(m.valid_from)) <= day)
            and (m.valid_to is None or date.fromisoformat(str(m.valid_to)) >= day)
        ),
        default=2147483647,
    )


def _rank_sources(
    rows: list[Row], contract: DatasetDefinition, date_field: str, view: View, vintage: bool
) -> list[Row]:
    rows.sort(key=lambda r: r["ingested_at"], reverse=True)
    rows.sort(
        key=lambda r: (
            r["provider_priority"],
            {"valid": 0, "warning": 1}.get(r["quality_status"], 2),
        )
    )
    by_fact: dict[tuple[Any, ...], Row] = {}
    for row in rows:
        fact = tuple(row[n] for n in contract.business_key)
        row["vintage_rank" if vintage else "source_rank"] = 1
        by_fact.setdefault(fact, row)
    ordered = sorted(
        by_fact.values(), key=lambda r: (r["instrument_id"], r[date_field], r["ingested_at"])
    )
    if view == "latest":
        by_instrument = {r["instrument_id"]: r for r in ordered}
        for row in by_instrument.values():
            row["latest_rank"] = 1
        return list(by_instrument.values())
    return ordered
