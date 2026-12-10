from __future__ import annotations

import base64
import json
import os

import pytest
from pydantic import ValidationError

from app.config.settings import Settings

_ENV_VARS_TO_CLEAR = (
    "ENV",
    "DATABASE_URL",
    "PLATFORM_DATABASE_URL",
    "MIGRATION_DATABASE_URL",
    "REDIS_URL",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "APP_DB_PASSWORD",
    "PLATFORM_DB_PASSWORD",
    "REDIS_PASSWORD",
    "JWT_SECRET",
    "DATA_ENCRYPTION_KEY",
    "DATA_ENCRYPTION_ACTIVE_KEY_ID",
    "DATA_ENCRYPTION_KEYS",
    "CORS_ORIGINS",
    "METRICS_TOKEN",
)


@pytest.fixture(autouse=True)
def _isolate_settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _ENV_VARS_TO_CLEAR:
        monkeypatch.delenv(var, raising=False)


def _valid_prod_env() -> dict[str, str]:
    key_v1 = base64.b64encode(b"A" * 32).decode("ascii")
    return {
        "ENV": "production",
        "POSTGRES_USER": "clinic_owner",
        "POSTGRES_PASSWORD": "ProdOwnerPassword#2026!",
        "POSTGRES_DB": "clinic",
        "APP_DB_PASSWORD": "ProdAppUserPassword#2026!",
        "PLATFORM_DB_PASSWORD": "ProdPlatformPassword#2026!",
        "REDIS_PASSWORD": "ProdRedisPassword#2026!",
        "JWT_SECRET": "x" * 64,
        "DATA_ENCRYPTION_KEY": key_v1,
        "DATA_ENCRYPTION_ACTIVE_KEY_ID": "v1",
        "CORS_ORIGINS": "https://app.clinicaexemplo.com.br",
        "METRICS_TOKEN": "metrics-prod-token-strong-value-1234",
    }


def test_development_defaults_allow_example_env() -> None:
    settings = Settings(ENV="development", _env_file=None)
    assert settings.using_dev_placeholder_secrets is True
    active_kid, keyring = settings.get_encryption_keyring()
    assert active_kid == "v1"
    assert len(keyring["v1"]) == 32


def test_production_accepts_strong_secrets() -> None:
    settings = Settings(_env_file=None, **_valid_prod_env())  # type: ignore[arg-type]
    assert settings.ENV == "production"
    assert settings.using_dev_placeholder_secrets is False
    assert settings.CORS_ORIGINS == ["https://app.clinicaexemplo.com.br"]


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("JWT_SECRET", "change-me-min-64-chars"),
        ("JWT_SECRET", "too-short"),
        ("DATA_ENCRYPTION_KEY", "base64-32-bytes"),
        ("DATA_ENCRYPTION_KEY", base64.b64encode(b"short").decode("ascii")),
        ("POSTGRES_PASSWORD", "change-me"),
        ("APP_DB_PASSWORD", "change-me-app"),
        ("PLATFORM_DB_PASSWORD", "change-me-platform"),
        ("REDIS_PASSWORD", "change-me-redis"),
        ("CORS_ORIGINS", "*"),
        ("CORS_ORIGINS", ""),
        ("METRICS_TOKEN", ""),
    ],
)
def test_production_fails_closed_on_weak_or_missing_secrets(
    field: str,
    bad_value: str,
) -> None:
    env = _valid_prod_env()
    env[field] = bad_value
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **env)  # type: ignore[arg-type]


def test_production_rejects_reused_db_role_passwords() -> None:
    env = _valid_prod_env()
    env["APP_DB_PASSWORD"] = env["POSTGRES_PASSWORD"]
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **env)  # type: ignore[arg-type]


def test_production_rejects_weak_postgres_password_even_when_urls_are_set() -> None:
    env = _valid_prod_env()
    env["DATABASE_URL"] = "postgresql+asyncpg://app_user:ProdAppUrlPass#2026!@db:5432/clinic"
    env["PLATFORM_DATABASE_URL"] = (
        "postgresql+asyncpg://app_platform:ProdPlatUrlPass#2026!@db:5432/clinic"
    )
    env["MIGRATION_DATABASE_URL"] = (
        "postgresql+asyncpg://clinic_owner:ProdMigUrlPass#2026!@db:5432/clinic"
    )
    env["REDIS_URL"] = "redis://:ProdRedisUrlPass#2026!@redis:6379/0"
    env["POSTGRES_PASSWORD"] = "change-me"
    with pytest.raises(ValidationError, match="POSTGRES_PASSWORD"):
        Settings(_env_file=None, **env)  # type: ignore[arg-type]


def test_production_rejects_weak_url_password_even_when_standalone_strong() -> None:
    env = _valid_prod_env()
    env["DATABASE_URL"] = "postgresql+asyncpg://app_user:ProdAppUrlPass#2026!@db:5432/clinic"
    env["PLATFORM_DATABASE_URL"] = (
        "postgresql+asyncpg://app_platform:ProdPlatUrlPass#2026!@db:5432/clinic"
    )
    env["MIGRATION_DATABASE_URL"] = "postgresql+asyncpg://clinic_owner:change-me@db:5432/clinic"
    env["REDIS_URL"] = "redis://:ProdRedisUrlPass#2026!@redis:6379/0"
    with pytest.raises(ValidationError, match="MIGRATION_DATABASE_URL"):
        Settings(_env_file=None, **env)  # type: ignore[arg-type]


def test_encryption_keyring_rotation_parses_multiple_keys() -> None:
    env = _valid_prod_env()
    key_v1 = env["DATA_ENCRYPTION_KEY"]
    key_v2 = base64.b64encode(b"B" * 32).decode("ascii")
    env["DATA_ENCRYPTION_ACTIVE_KEY_ID"] = "v2"
    env["DATA_ENCRYPTION_KEYS"] = json.dumps({"v1": key_v1, "v2": key_v2})

    settings = Settings(_env_file=None, **env)  # type: ignore[arg-type]
    active_kid, keyring = settings.get_encryption_keyring()
    assert active_kid == "v2"
    assert set(keyring.keys()) == {"v1", "v2"}
    assert len(keyring["v2"]) == 32


def test_cors_origins_parses_comma_and_json_formats() -> None:
    env = _valid_prod_env()
    env["CORS_ORIGINS"] = "https://a.example.com, https://b.example.com"
    assert Settings(_env_file=None, **env).CORS_ORIGINS == [  # type: ignore[arg-type]
        "https://a.example.com",
        "https://b.example.com",
    ]
    env["CORS_ORIGINS"] = '["https://c.example.com"]'
    assert Settings(_env_file=None, **env).CORS_ORIGINS == [  # type: ignore[arg-type]
        "https://c.example.com"
    ]
    assert os.getenv("ENV") is None
