"""HTTP request definitions for the R2 collector. Credentials stay in Settings."""

from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, model_validator

from asset_data.metadata.registry import read_document

type ResourceId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]+$")]


class ApiKey(BaseModel, extra="forbid"):
    type: Literal["api_key"]
    env: Literal["ASSET_DATA_FRED_API_KEY"]


class Endpoint(BaseModel, extra="forbid"):
    method: Literal["GET"]
    path: str = Field(pattern=r"^/[A-Za-z0-9._/-]+$")
    params: dict[str, str | int]
    resources: list[ResourceId] = Field(min_length=1)

    def parameters(self, resource: str, start: date, end: date) -> dict[str, str | int]:
        tokens = {
            "{resource_id}": resource,
            "{start_date}": start.isoformat(),
            "{end_date}": end.isoformat(),
            "{year}": str(start.year),
        }
        result: dict[str, str | int] = {}
        for key, value in self.params.items():
            if key.lower() == "api_key":
                raise ValueError("Supply API credentials via Settings")
            if isinstance(value, str) and ("{" in value or "}" in value):
                if value not in tokens:
                    raise ValueError(f"Unknown request placeholder for {key}")
                value = tokens[value]
            result[key] = value
        return result


class Provider(BaseModel, extra="forbid"):
    provider_id: ResourceId
    base_url: str
    auth: ApiKey | None = None
    license_note: str
    endpoints: dict[ResourceId, Endpoint] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_requests(self) -> Self:
        url = urlsplit(self.base_url)
        if url.scheme != "https" or not url.hostname or self.base_url != f"https://{url.hostname}":
            raise ValueError("Expected an HTTPS origin")
        if (self.auth or self.provider_id == "fred") and not (
            self.auth and self.provider_id == "fred" and url.hostname == "api.stlouisfed.org"
        ):
            raise ValueError("FRED credentials require the official FRED origin")
        seen: set[str] = set()
        for endpoint in self.endpoints.values():
            endpoint.parameters(endpoint.resources[0], date.min, date.max)
            if len(endpoint.resources) > 1 and "{resource_id}" not in endpoint.params.values():
                raise ValueError("Shared endpoints must select a resource")
            if self.provider_id == "fred" and endpoint.params.get("series_id") != "{resource_id}":
                raise ValueError("FRED series_id must select the resource")
            if self.provider_id == "us_treasury" and endpoint.params.get("data") != "{resource_id}":
                raise ValueError("Treasury data must select the resource")
            for resource in endpoint.resources:
                if resource in seen:
                    raise ValueError(f"Duplicate resource {self.provider_id}/{resource}")
                seen.add(resource)
        return self

    def endpoint_for(self, resource: str) -> Endpoint:
        for endpoint in self.endpoints.values():
            if resource in endpoint.resources:
                return endpoint
        raise ValueError(f"Unknown resource {self.provider_id}/{resource}")


def load_providers(root: Path) -> dict[str, Provider]:
    providers: dict[str, Provider] = {}
    for path in sorted((root / "providers").glob("*.yaml")):
        provider = Provider.model_validate(read_document(path))
        if provider.provider_id != path.stem:
            raise ValueError(f"Provider ID must match {path.name}")
        providers[path.stem] = provider
    return providers
