from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime, time
from typing import Any, Literal

import pandas as pd

from asset_data.metadata.facts import fact_hash
from asset_data.metadata.manifests import DatasetRelease, SourceOutcome
from asset_data.metadata.models import DatasetContract
from asset_data.metadata.references import SourceReferences
from asset_data.metadata.registry import DOMAIN_VIEWS
from asset_data.release.catalog import ReleaseReader
from asset_data.settings import Settings
from asset_data.storage.object_store import ObjectStore, S3ObjectStore
from asset_data.storage.parquet import read_records
from asset_data.validate.contracts import PUBLISHABLE
from quant_data_client.compat import LEGACY_COLUMNS
from quant_data_client.views import describe, matching_series, project

SERIES = "series_observations"
MARKET = "market_bars"
type Row = dict[str, Any]
type View = Literal["history", "latest", "revisions"]


class QuantDataClient:
    """Read immutable release files using dataset-scoped release IDs."""

    def __init__(self, store: ObjectStore, *, release_id: str | None = None) -> None:
        self.store = store
        self.catalog = ReleaseReader(store)
        self.release_id = release_id

    @classmethod
    def from_settings(cls, settings: Settings, *, release_id: str | None = None) -> QuantDataClient:
        return cls(S3ObjectStore.from_settings(settings), release_id=release_id)

    def list_datasets(self) -> list[str]:
        """List available domain views for the selected release or current heads."""
        published = {release.dataset_id for release in self._releases()}
        return sorted(name for name, view in DOMAIN_VIEWS.items() if view.source in published)

    def describe_dataset(self, dataset_id: str) -> dict[str, Any]:
        view = DOMAIN_VIEWS[dataset_id]
        release = self.catalog.resolve(view.source, self.release_id)
        return describe(dataset_id, view, release, self.catalog.contract(release))

    def get_dataset(
        self,
        dataset_id: str,
        *,
        start: date | None = None,
        end: date | None = None,
        vintage: date | None = None,
    ) -> pd.DataFrame:
        """Read one domain view from a single pinned release, optionally as of a UTC day."""
        view = DOMAIN_VIEWS[dataset_id]
        release = self.catalog.resolve(view.source, self.release_id)
        registry = self.catalog.references(release)
        columns = list(dict.fromkeys(key for key in view.projection.values() if key is not None))
        frame = self._query(
            release,
            matching_series(view, registry),
            start,
            end,
            "history",
            vintage,
            columns,
            registry=registry,
        )
        frame = project(frame, view)
        frame.attrs.update(dataset_id=dataset_id, source_dataset_id=release.dataset_id)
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
        release = self.catalog.resolve(SERIES, self.release_id)
        return self._query(release, instrument_ids, start, end, "history", vintage, columns)

    def get_series_revisions(
        self, instrument_id: str, observation_date: date, *, columns: Sequence[str] | None = None
    ) -> pd.DataFrame:
        release = self.catalog.resolve(SERIES, self.release_id)
        return self._query(
            release, [instrument_id], observation_date, observation_date, "revisions", None, columns
        )

    def get_latest_series(
        self, instrument_ids: Sequence[str] | None = None, *, columns: Sequence[str] | None = None
    ) -> pd.DataFrame:
        release = self.catalog.resolve(SERIES, self.release_id)
        return self._query(release, instrument_ids, None, None, "latest", None, columns)

    def get_market_history(
        self,
        instrument_ids: Sequence[str],
        start: date,
        end: date,
        vintage: date | None = None,
        *,
        columns: Sequence[str] | None = None,
    ) -> pd.DataFrame:
        release = self.catalog.resolve(MARKET, self.release_id)
        return self._query(release, instrument_ids, start, end, "history", vintage, columns)

    def get_latest_market(
        self, instrument_ids: Sequence[str] | None = None, *, columns: Sequence[str] | None = None
    ) -> pd.DataFrame:
        release = self.catalog.resolve(MARKET, self.release_id)
        return self._query(release, instrument_ids, None, None, "latest", None, columns)

    def _registry(self, release: DatasetRelease | None) -> SourceReferences:
        if release is None:
            return SourceReferences(providers=[], instruments=[], mappings=[])
        return self.catalog.references(release)

    def _releases(self) -> list[DatasetRelease]:
        releases: list[DatasetRelease] = []
        for dataset in (MARKET, SERIES):
            try:
                releases.append(self.catalog.resolve(dataset, self.release_id))
            except FileNotFoundError:
                continue
        if self.release_id and not releases:
            raise FileNotFoundError(f"Unknown release: {self.release_id}")
        return releases

    def list_instruments(
        self,
        *,
        asset_class: str | None = None,
        availability_status: str | None = None,
        enabled_only: bool = True,
    ) -> pd.DataFrame:
        releases = self._releases()
        registry = self._registry(max(releases, key=lambda r: r.created_at, default=None))
        rows: list[Row] = []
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
        registry = self._registry(max(releases, key=lambda r: r.created_at, default=None))
        selected = set(instrument_ids) if instrument_ids is not None else None
        results: dict[str, Row] = {
            item.instrument_id: {
                "instrument_id": item.instrument_id,
                "asset_class": item.asset_class,
                "frequency": item.frequency,
                "latest_observation_date": None,
                "latest_ingested_at": None,
                "freshness_status": "missing",
                "source_outcomes": {},
            }
            for item in registry.instruments
            if selected is None or item.instrument_id in selected
        }
        for release in releases:
            source_registry = self._registry(release)
            date_field = self.catalog.contract(release).partition.date_field
            history = self._query(
                release,
                list(results),
                None,
                None,
                "history",
                None,
                ["instrument_id", "provider_id", date_field, "ingested_at"],
                registry=source_registry,
            )
            pairs = {
                (m.instrument_id, m.provider_id) for m in source_registry.mappings if m.enabled
            }
            for row in history.to_dict("records"):
                identifier = str(row["instrument_id"])
                item = results[identifier]
                pairs.add((identifier, str(row["provider_id"])))
                if (
                    item["latest_observation_date"] is None
                    or row[date_field] > item["latest_observation_date"]
                ):
                    item["latest_observation_date"] = row[date_field]
                if (
                    item["latest_ingested_at"] is None
                    or row["ingested_at"] > item["latest_ingested_at"]
                ):
                    item["latest_ingested_at"] = row["ingested_at"]
            for source, outcome in release.outcomes.items():
                report = outcome.model_dump()
                per_instrument = report.pop("by_instrument", {})
                for identifier, item in results.items():
                    if per_instrument:
                        if identifier in per_instrument:
                            item["source_outcomes"][source] = SourceOutcome.model_validate(
                                per_instrument[identifier]
                            ).model_dump()
                    elif report.get("instrument_id") == identifier or (
                        not report.get("instrument_id") and (identifier, source) in pairs
                    ):
                        item["source_outcomes"][source] = report
        as_of = releases[0].created_at if self.release_id else datetime.now(UTC)
        for identifier, item in results.items():
            config = registry.instrument(identifier)
            if config.availability_status == "unavailable":
                item["freshness_status"] = "unavailable"
            elif item["latest_observation_date"] is not None:
                days = (as_of.astimezone(UTC).date() - item["latest_observation_date"]).days
                threshold = config.metadata_json.get(
                    "freshness_max_calendar_days", 2 if config.asset_class == "crypto" else 5
                )
                item["freshness_status"] = "stale" if days > threshold else "valid"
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
        instrument_ids: Sequence[str] | None,
        start: date | None,
        end: date | None,
        view: View,
        vintage: date | None,
        columns: Sequence[str] | None,
        *,
        registry: SourceReferences | None = None,
    ) -> pd.DataFrame:
        contract = self.catalog.contract(release)
        date_field = contract.partition.date_field
        output = [*LEGACY_COLUMNS[release.dataset_id], "provider", "provider_priority"]
        if view != "revisions":
            output.append("vintage_rank" if vintage else "source_rank")
        if view == "latest":
            output.append("latest_rank")
        if columns is not None:
            if unknown := set(columns).difference(output, contract.fields):
                raise ValueError(f"Unknown columns for {release.dataset_id}: {sorted(unknown)}")
            output = list(columns)
        ids = set(instrument_ids) if instrument_ids is not None else None
        groups: defaultdict[tuple[Any, ...], list[Row]] = defaultdict(list)
        needed = set(output).union(
            contract.business_key,
            {
                date_field,
                "quality_status",
                "ingested_at",
                "provider_symbol",
                "provider_vintage_date",
                "available_at",
                "vintage_source",
            },
        )
        if "quality_flags_json" in output:
            needed.add("quality_flags")
        projected = None if "record_hash" in output else [n for n in contract.fields if n in needed]
        for file in release.files:
            if (
                (start and file.max_date < start)
                or (end and file.min_date > end)
                or (ids is not None and not ids)
            ):
                continue
            for row in read_records(self.store, file, columns=projected):
                day = row[date_field]
                if (
                    row["quality_status"] not in PUBLISHABLE
                    or (ids is not None and row["instrument_id"] not in ids)
                    or (start and day < start)
                    or (end and day > end)
                ):
                    continue
                key = tuple(row.get(name) for name in contract.business_key)
                groups[key].append(row)
        registry = registry or self._registry(release)
        providers = {p.provider_id: p.name for p in registry.providers}
        cutoff = datetime.combine(vintage, time.max, tzinfo=UTC) if vintage else None
        eligible: list[Row] = []
        for versions in groups.values():
            candidates: list[Row] = []
            for row in _versions(versions, contract, output, cutoff):
                row["provider"] = providers.get(row["provider_id"], row["provider_id"])
                row["provider_priority"] = _priority(registry, row, date_field)
                candidates.append(row)
            eligible.extend(candidates if view == "revisions" else candidates[-1:])
        if view == "revisions":
            eligible.sort(
                key=lambda r: (
                    r["provider_priority"],
                    r.get("provider_vintage_date") or date.max,
                    r["version_no"],
                )
            )
        else:
            eligible = _rank_sources(eligible, contract, date_field, view, bool(vintage))
        frame = pd.DataFrame(eligible, columns=output)
        frame.attrs.update(
            dataset_id=release.dataset_id,
            release_id=release.release_id,
            contract_version=release.contract_version,
        )
        return frame


def _versions(
    rows: list[Row], contract: DatasetContract, output: list[str], cutoff: datetime | None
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
            row["quality_flags_json"] = json.loads(row.get("quality_flags") or "[]")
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
    rows: list[Row], contract: DatasetContract, date_field: str, view: View, vintage: bool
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
        fact = tuple(row.get(n) for n in contract.business_key if n != "provider_id")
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
