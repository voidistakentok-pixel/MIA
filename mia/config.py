"""Environment-based configuration. All settings are read from MIA_* variables or a .env file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="MIA_", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    database_url: str = "postgresql+psycopg://mia:mia_dev_password@localhost:5432/mia"
    database_echo: bool = False
    data_dir: Path = Path("data")
    log_level: str = "INFO"
    log_json: bool = False

    # Contact address sent in the SEC User-Agent header, as SEC fair-access rules require.
    contact_email: str | None = None
    http_timeout_seconds: float = 30.0

    # Provider credentials. Each is optional; adapters that need a missing key are reported as
    # unavailable and are never called.
    fred_api_key: SecretStr | None = None
    bls_api_key: SecretStr | None = None
    alpaca_key_id: SecretStr | None = None
    alpaca_secret_key: SecretStr | None = None
    nasdaq_data_link_api_key: SecretStr | None = None
    goldapi_key: SecretStr | None = None
    # Databento historical market data (Quant Research Lab). Metered: see docs/quant/.
    databento_api_key: SecretStr | None = None

    # API perimeter. When api_key is set, every /api/* request must send it in X-API-Key.
    # Required in production. Rate limits are per client IP and per process; 0 disables a limit.
    api_key: SecretStr | None = None
    rate_limit_per_minute: int = Field(default=120, ge=0)
    # Browser origins allowed to call the API cross-origin (comma-separated, e.g. the Vercel site).
    # Empty means same-origin only. Requests still need X-API-Key; CORS is not authentication.
    cors_origins: str = ""
    ask_rate_limit_per_minute: int = Field(default=6, ge=0)
    # Open live-update connections allowed at once (see mia/api/live.py).
    live_max_connections: int = Field(default=100, ge=1)

    # Scheduled ingestion (mia schedule run). Each available source runs every interval over the
    # lookback window; failures retry with exponential backoff; a run is "interrupted" if it stays
    # running longer than stale_after.
    schedule_interval_hours: float = Field(default=24.0, gt=0)
    schedule_lookback_days: int = Field(default=365, ge=1)
    schedule_retries: int = Field(default=2, ge=0)
    schedule_retry_backoff_seconds: float = Field(default=60.0, ge=0)
    schedule_stale_after_minutes: int = Field(default=180, ge=1)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]

    @model_validator(mode="after")
    def _production_database(self) -> "Settings":
        """Production uses PostgreSQL through psycopg and never the development password."""
        if self.app_env != "production":
            return self
        if not self.database_url.startswith("postgresql+psycopg://"):
            raise ValueError(
                "MIA_DATABASE_URL must start with postgresql+psycopg:// when MIA_APP_ENV=production"
            )
        if "mia_dev_password" in self.database_url:
            raise ValueError("MIA_DATABASE_URL uses the development password; set a production one")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
