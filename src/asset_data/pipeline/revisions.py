"""Compare candidate facts with visible peer observations and prior captures."""

from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

from asset_data.domain import QualityStatus, SeriesObservation
from asset_data.metadata.facts import fact_hash, history_row
from asset_data.metadata.models import DatasetDefinition
from asset_data.metadata.references import SourceReferences
from asset_data.validate.batch import BatchQualityError
from asset_data.validate.checks import QualityEngine

type Row = dict[str, Any]


class ReleaseWindow:
    def __init__(
        self,
        contract: DatasetDefinition,
        committed: Iterable[Row],
        repeats: Iterable[Row] = (),
    ) -> None:
        self.contract = contract
        self.history: dict[tuple[Any, ...], dict[datetime, tuple[str, Row, bool]]] = defaultdict(
            dict
        )
        self.peers: dict[tuple[str, date], list[Row]] = defaultdict(list)
        for row in repeats:
            self.history[self._key(row)][row["ingested_at"]] = (
                fact_hash(contract, row),
                row,
                False,
            )
        for row in committed:
            self.history[self._key(row)][row["ingested_at"]] = (fact_hash(contract, row), row, True)
            self._index_peer(row)

    def _index_peer(self, row: Row) -> None:
        self.peers[(row["instrument_id"], row["observation_date"])].append(row)

    def _key(self, row: Row) -> tuple[Any, ...]:
        return (
            *(row.get(field) for field in self.contract.business_key),
            row.get("provider_vintage_date"),
        )

    def changes(self, batch: list[Row]) -> tuple[list[Row], list[Row]]:
        updates: list[Row] = []
        repeats: list[Row] = []
        for row in batch:
            captured = row["ingested_at"]
            digest = fact_hash(self.contract, row)
            events = self.history[self._key(row)]
            if captured in events:
                if events[captured][0] != digest:
                    raise ValueError(
                        "Conflicting facts with identical key, vintage and capture time"
                    )
                continue
            before = max((at for at in events if at < captured), default=None)
            if before is not None and events[before][0] == digest:
                repeats.append(row)
                continue
            updates.append(row)
            after = min((at for at in events if at > captured), default=None)
            if after is not None:
                next_digest, next_row, published = events[after]
                if published and next_digest == digest:
                    raise ValueError(
                        "Earlier capture would duplicate a published transition. "
                        "Replay from a release preceding both captures."
                    )
                if not published and next_digest != digest:
                    # This capture was a repeat before the late correction. Its value
                    # now changes the timeline back at its original availability.
                    updates.append(next_row)
        return updates, repeats

    def review(
        self,
        batches: dict[str, list[Row]],
        quality: QualityEngine,
        registry: SourceReferences,
    ) -> tuple[dict[str, tuple[list[Row], list[Row]]], dict[str, ValueError]]:
        """Only compare accepted transitions. Remove rejected peers before finalizing flags."""
        eligible: dict[str, tuple[list[Row], list[Row]]] = {}
        failures: dict[str, ValueError] = {}
        for provider, batch in batches.items():
            try:
                eligible[provider] = self.changes(batch)
            except ValueError as error:
                failures[provider] = error
        for provider in eligible:
            for row in batches[provider]:
                self._index_peer(row)
        while eligible:
            checked: dict[str, tuple[list[Row], list[Row]]] = {}
            for provider, (updates, repeats) in eligible.items():
                try:
                    reviewed = (
                        [self._check_peers(row, quality, registry) for row in updates],
                        [self._check_peers(row, quality, registry) for row in repeats],
                    )
                    if any(
                        row.get("_quarantined")
                        for group in reviewed
                        for row in group
                    ):
                        raise BatchQualityError(row for group in reviewed for row in group)
                    checked[provider] = reviewed
                except ValueError as error:
                    failures[provider] = error
            if checked.keys() == eligible.keys():
                return checked, failures
            # A rejected batch may have generated warnings on a surviving batch.
            rejected = {id(row) for p in eligible.keys() - checked.keys() for row in batches[p]}
            for key, peers in self.peers.items():
                self.peers[key] = [row for row in peers if id(row) not in rejected]
            eligible = {p: eligible[p] for p in checked}
        return {}, failures

    def _check_peers(self, row: Row, quality: QualityEngine, registry: SourceReferences) -> Row:
        latest: dict[str, Row] = {}
        current_row = history_row(self.contract, row)
        for peer in self.peers[(row["instrument_id"], row["observation_date"])]:
            peer = history_row(self.contract, peer)
            provider = peer["provider_id"]
            if (
                provider == row["provider"]
                or peer["available_at"] > current_row["available_at"]
                or peer["ingested_at"] > row["ingested_at"]
            ):
                continue
            current = latest.get(provider)
            if current is None or (peer["available_at"], peer["ingested_at"]) > (
                current["available_at"],
                current["ingested_at"],
            ):
                latest[provider] = peer
        if not latest:
            return row
        obs = SeriesObservation.model_validate(
            current_row | {"quality_flags": row.get("_findings", [])}
        )
        for provider, peer in latest.items():
            quality.evaluate_cross_source(
                obs,
                asset_class=registry.instrument(obs.instrument_id).asset_class,
                other_provider=provider,
                other_value=peer["value"],
            )
        reviewed = row.copy()
        if obs.quality_status == QualityStatus.QUARANTINED:
            reviewed["_quarantined"] = True
        if obs.quality_flags:
            reviewed["_findings"] = [f.model_dump(mode="json") for f in obs.quality_flags]
            reviewed["quality_flags"] = list(
                dict.fromkeys([*row["quality_flags"], *(f.rule_id for f in obs.quality_flags)])
            )
        return reviewed
