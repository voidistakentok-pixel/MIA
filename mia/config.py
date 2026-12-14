"""Environment-based configuration. All settings are read from MIA_* variables or a .env file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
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


@lru_cache
def get_settings() -> Settings:
    return Settings()
