from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_config_root() -> Path:
    local = Path("config")
    packaged = Path(__file__).resolve().parent / "config"
    return packaged if packaged.is_dir() and not local.exists() else local


class Settings(BaseSettings):
    """Runtime configuration loaded from ASSET_DATA_* environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="ASSET_DATA_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://asset_data_writer@localhost:5432/asset_data"
    reader_database_url: str | None = None
    raw_root: Path = Path("data/raw")
    config_root: Path = Field(default_factory=_default_config_root)
    log_level: str = "INFO"
    fred_api_key: str | None = Field(default=None, repr=False)
    r2_endpoint_url: str | None = None
    r2_bucket: str | None = None
    r2_access_key_id: str | None = Field(default=None, repr=False)
    r2_secret_access_key: str | None = Field(default=None, repr=False)
    r2_staging_accepted: bool = False
    http_timeout_seconds: float = 30.0
    max_http_attempts: int = 4
    market_lookback_sessions: int = 7

    @property
    def effective_reader_database_url(self) -> str:
        return self.reader_database_url or self.database_url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
