"""Compare candidate facts with visible peer observations and prior captures."""

import json
from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

from asset_data.contracts import DatasetContract, fact_hash
from asset_data.domain import QualityStatus, SeriesObservation
from asset_data.quality import QualityEngine
from asset_data.registry.loader import Registry

type Row = dict[str, Any]


class ReleaseWindow:
    def __init__(
        self,
        contract: DatasetContract,
        committed: Iterable[Row],
        batches: Iterable[list[Row]],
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
        for batch in batches:
            for row in batch:
                self._index_peer(row)

    def _index_peer(self, row: Row) -> None:
        if self.contract.dataset_id == "series_observations" and row["quality_status"] in {
            QualityStatus.VALID,
            QualityStatus.WARNING,
        }:
            self.peers[(row["instrument_id"], row["observation_date"])].append(row)

    def _key(self, row: Row) -> tuple[Any, ...]:
        return (
            *(row.get(field) for field in self.contract.business_key),
            row.get("provider_vintage_date"),
        )

    def changes(
        self, batch: list[Row], quality: QualityEngine, registry: Registry
    ) -> tuple[list[Row], list[Row]]:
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
            if self.contract.dataset_id == "series_observations":
                row = self._check_peers(row, quality, registry)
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

    def _check_peers(self, row: Row, quality: QualityEngine, registry: Registry) -> Row:
        latest: dict[str, Row] = {}
        for peer in self.peers[(row["instrument_id"], row["observation_date"])]:
            provider = peer["provider_id"]
            if (
                provider == row["provider_id"]
                or peer["available_at"] > row["available_at"]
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
            row | {"quality_flags": json.loads(row["quality_flags"])}
        )
        for provider, peer in latest.items():
            quality.evaluate_cross_source(
                obs,
                asset_class=registry.instrument(obs.instrument_id).asset_class,
                other_provider=provider,
                other_value=peer["value"],
            )
        if obs.quality_status == QualityStatus.QUARANTINED:
            raise ValueError("Source batch failed cross_source_deviation")
        return row | {
            "quality_status": obs.quality_status,
            "quality_flags": json.dumps(
                [f.model_dump(mode="json") for f in obs.quality_flags], sort_keys=True
            ),
        }
