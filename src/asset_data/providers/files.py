from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class ImportMapping(BaseModel):
    """An operator-reviewed export mapping. Both permission and admission are opt-in."""

    model_config = ConfigDict(extra="forbid")
    authorized: bool = False
    admitted: bool = False
    version: str = Field(min_length=1)
    dataset_id: Literal["series_observations"]
    contract_version: int
    symbols: dict[str, str] = Field(min_length=1)
    columns: dict[str, str]
    frequency: str

    @property
    def sha256(self) -> str:
        data = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(data.encode()).hexdigest()

    @classmethod
    def from_yaml(cls, path: Path) -> ImportMapping:
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class RawDatasetBatch:
    name: str
    content: bytes
    content_type: str
    run_id: str


def import_file(path: Path, mapping: ImportMapping, run_id: str) -> RawDatasetBatch:
    """Read the authorized export as opaque bytes. Parsing follows raw persistence."""
    if not mapping.authorized:
        raise PermissionError("Wind export storage authorization is required")
    content_type = {
        ".csv": "text/csv",
        ".parquet": "application/vnd.apache.parquet",
    }.get(path.suffix.lower(), "application/octet-stream")
    return RawDatasetBatch(path.name, path.read_bytes(), content_type, run_id)
