"""Keep failed attempts observable across jobs without moving a dataset pointer."""

from typing import Any

from pydantic import TypeAdapter

from asset_data.metadata.manifests import SourceOutcome
from asset_data.storage.object_store import ObjectStore, WriteConflict
from asset_data.storage.writes import write_if_unchanged


class SourceAttempt(SourceOutcome):
    attempted_at: str
    instruments: list[str]
    run_id: str


_stream_map = TypeAdapter(dict[str, dict[str, SourceAttempt]])


class SourceFreshness:
    def __init__(self, store: ObjectStore, dataset_id: str) -> None:
        self.store = store
        self.key = f"ops/checkpoints/ingestion/{dataset_id}/failed-streams.json"

    def _failures(self) -> tuple[dict[str, dict[str, SourceAttempt]], str | None]:
        try:
            obj = self.store.get(self.key)
        except FileNotFoundError:
            return {}, None
        return _stream_map.validate_json(obj.body), obj.etag

    def record_failures(self, attempts: dict[str, SourceAttempt]) -> None:
        failures = {p: o for p, o in attempts.items() if o.status == "failed"}
        if not failures:
            return
        for _ in range(5):
            pending, etag = self._failures()
            for provider, result in failures.items():
                streams = pending.setdefault(provider, {})
                for instrument in result.instruments:
                    old = streams.get(instrument)
                    if old is None or old.attempted_at <= result.attempted_at:
                        streams[instrument] = result
            try:
                write_if_unchanged(
                    self.store, self.key, _stream_map.dump_json(pending), expected_etag=etag
                )
                return
            except WriteConflict:
                continue
        raise WriteConflict(self.key)

    def merge(
        self, previous: dict[str, SourceOutcome], current: dict[str, SourceAttempt]
    ) -> dict[str, SourceOutcome]:
        merged = dict(previous)
        pending, _ = self._failures()
        providers = pending.keys() | current.keys()
        for provider in providers:
            previous_source = previous.get(provider)
            streams: dict[str, dict[str, Any]] = {}
            if previous_source:
                streams.update(getattr(previous_source, "by_instrument", {}))
            updates = list(pending.get(provider, {}).items())
            if result := current.get(provider):
                updates.extend((instrument, result) for instrument in result.instruments)
            for instrument, outcome in updates:
                record = outcome.model_dump(mode="json")
                old = streams.get(instrument, {})
                if record["attempted_at"] < old.get("attempted_at", ""):
                    continue
                # A published success supersedes a failure marker for the same clock tick.
                if (
                    record["attempted_at"] == old.get("attempted_at")
                    and record["status"] == "failed"
                    and old.get("status") == "success"
                    and record["run_id"] == old.get("run_id")
                ):
                    continue
                if outcome.status == "failed":
                    record["last_success_at"] = old.get("last_success_at")
                record["instrument_id"] = instrument
                streams[instrument] = record
            if streams:
                summary = max(
                    streams.values(), key=lambda r: (r["status"] == "failed", r["attempted_at"])
                )
                merged[provider] = SourceOutcome.model_validate(
                    dict(summary, by_instrument=streams)
                )
        return merged
