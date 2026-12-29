"""Provenance for a single archived API response or authorized export."""

from datetime import date

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class RawManifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    source: str
    source_dataset: str
    run_id: str
    raw_key: str
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    fetched_at: AwareDatetime
    parser_version: str
    mapping_version: str
    content_type: str | None = None

    # Fields absent from pre-migration manifests can still be read for investigation.
    dataset_id: str | None = None
    contract_version: int | None = None
    registry_version: str | None = None
    observation_start: date | None = None
    observation_end: date | None = None
    instrument_id: str | None = None
    provider_symbol: str | None = None
    http_status: int | None = None
    request_host: str | None = None
    request_path: str | None = None
    request_params: dict[str, str] = Field(default_factory=dict)
    filename: str | None = None
    mapping_sha256: str | None = None
