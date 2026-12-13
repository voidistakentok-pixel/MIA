from pathlib import Path

from mia.config import Settings


def test_defaults_are_safe_for_development(monkeypatch):
    for key in ("MIA_APP_ENV", "MIA_DATABASE_URL", "MIA_DATA_DIR", "MIA_LOG_JSON"):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(_env_file=None)
    assert settings.app_env == "development"
    assert settings.data_dir == Path("data")
    assert settings.database_url.startswith("postgresql+psycopg://")
    assert settings.log_json is False


def test_environment_overrides(monkeypatch, tmp_path):
    monkeypatch.setenv("MIA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MIA_LOG_JSON", "true")
    monkeypatch.setenv("MIA_APP_ENV", "test")
    settings = Settings(_env_file=None)
    assert settings.data_dir == tmp_path
    assert settings.log_json is True
    assert settings.app_env == "test"
