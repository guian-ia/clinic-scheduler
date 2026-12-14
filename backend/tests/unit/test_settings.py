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
    "OTP_HMAC_SECRET",
    "DATA_ENCRYPTION_KEY",
    "DATA_ENCRYPTION_ACTIVE_KEY_ID",
    "DATA_ENCRYPTION_KEYS",
    "CORS_ORIGINS",
    "METRICS_TOKEN",
    "TURNSTILE_SECRET",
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
        "OTP_HMAC_SECRET": "o" * 48,
        "DATA_ENCRYPTION_KEY": key_v1,
        "DATA_ENCRYPTION_ACTIVE_KEY_ID": "v1",
        "CORS_ORIGINS": "https://app.clinicaexemplo.com.br",
        "METRICS_TOKEN": "metrics-prod-token-strong-value-1234",
        "TURNSTILE_SECRET": "turnstile-prod-secret-strong-1234",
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
    env["DATABASE_URL"] = "postgresql+asyncpg://app_user:ProdAppUserPassword2026@db:5432/clinic"
    env["PLATFORM_DATABASE_URL"] = (
        "postgresql+asyncpg://app_platform:ProdPlatformPassword2026@db:5432/clinic"
    )
    env["MIGRATION_DATABASE_URL"] = (
        "postgresql+asyncpg://clinic_owner:ProdOwnerPassword2026@db:5432/clinic"
    )
    env["REDIS_URL"] = "redis://:ProdRedisPassword2026@redis:6379/0"
    env["APP_DB_PASSWORD"] = "ProdAppUserPassword2026"
    env["PLATFORM_DB_PASSWORD"] = "ProdPlatformPassword2026"
    env["REDIS_PASSWORD"] = "ProdRedisPassword2026"
    env["POSTGRES_PASSWORD"] = "change-me"
    with pytest.raises(ValidationError, match="POSTGRES_PASSWORD"):
        Settings(_env_file=None, **env)  # type: ignore[arg-type]


def test_production_rejects_weak_url_password_even_when_standalone_strong() -> None:
    env = _valid_prod_env()
    env["DATABASE_URL"] = "postgresql+asyncpg://app_user:ProdAppUserPassword2026@db:5432/clinic"
    env["PLATFORM_DATABASE_URL"] = (
        "postgresql+asyncpg://app_platform:ProdPlatformPassword2026@db:5432/clinic"
    )
    env["MIGRATION_DATABASE_URL"] = "postgresql+asyncpg://clinic_owner:change-me@db:5432/clinic"
    env["REDIS_URL"] = "redis://:ProdRedisPassword2026@redis:6379/0"
    env["APP_DB_PASSWORD"] = "ProdAppUserPassword2026"
    env["PLATFORM_DB_PASSWORD"] = "ProdPlatformPassword2026"
    env["REDIS_PASSWORD"] = "ProdRedisPassword2026"
    with pytest.raises(ValidationError, match="MIGRATION_DATABASE_URL"):
        Settings(_env_file=None, **env)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_char", ["#", "@", "/", "?", ":"])
def test_production_rejects_unencoded_reserved_chars_in_url_password(bad_char: str) -> None:
    env = _valid_prod_env()
    raw_pw = f"ProdOwner{bad_char}Pass2026"
    env["POSTGRES_PASSWORD"] = raw_pw
    env["MIGRATION_DATABASE_URL"] = (
        f"postgresql+asyncpg://clinic_owner:{raw_pw}@db:5432/clinic"
    )
    with pytest.raises(ValidationError, match="caracteres reservados") as exc_info:
        Settings(_env_file=None, **env)  # type: ignore[arg-type]
    assert raw_pw not in str(exc_info.value)


def test_production_accepts_percent_encoded_reserved_chars_when_consistent() -> None:
    from urllib.parse import quote

    env = _valid_prod_env()
    raw_pw = "ProdOwner#2026!"
    enc_pw = quote(raw_pw, safe="")
    env["POSTGRES_PASSWORD"] = raw_pw
    env["MIGRATION_DATABASE_URL"] = (
        f"postgresql+asyncpg://clinic_owner:{enc_pw}@db:5432/clinic"
    )
    settings = Settings(_env_file=None, **env)  # type: ignore[arg-type]
    assert settings.POSTGRES_PASSWORD.get_secret_value() == raw_pw


@pytest.mark.parametrize(
    ("pw_field", "url_field"),
    [
        ("POSTGRES_PASSWORD", "MIGRATION_DATABASE_URL"),
        ("APP_DB_PASSWORD", "DATABASE_URL"),
        ("PLATFORM_DB_PASSWORD", "PLATFORM_DATABASE_URL"),
        ("REDIS_PASSWORD", "REDIS_URL"),
    ],
)
def test_production_rejects_mismatched_standalone_and_url_passwords(
    pw_field: str,
    url_field: str,
) -> None:
    env = _valid_prod_env()
    env["APP_DB_PASSWORD"] = "ProdAppUserPassword2026"
    env["PLATFORM_DB_PASSWORD"] = "ProdPlatformPassword2026"
    env["POSTGRES_PASSWORD"] = "ProdOwnerPassword2026"
    env["REDIS_PASSWORD"] = "ProdRedisPassword2026"
    env["DATABASE_URL"] = "postgresql+asyncpg://app_user:ProdAppUserPassword2026@db:5432/clinic"
    env["PLATFORM_DATABASE_URL"] = (
        "postgresql+asyncpg://app_platform:ProdPlatformPassword2026@db:5432/clinic"
    )
    env["MIGRATION_DATABASE_URL"] = (
        "postgresql+asyncpg://clinic_owner:ProdOwnerPassword2026@db:5432/clinic"
    )
    env["REDIS_URL"] = "redis://:ProdRedisPassword2026@redis:6379/0"

    env[pw_field] = "DifferentStrongPassword2026"
    with pytest.raises(ValidationError, match=f"{pw_field}.*{url_field}") as exc_info:
        Settings(_env_file=None, **env)  # type: ignore[arg-type]
    assert "DifferentStrongPassword2026" not in str(exc_info.value)


def test_component_passwords_with_reserved_chars_and_spaces_roundtrip_in_urls() -> None:
    from urllib.parse import unquote, urlparse

    env = _valid_prod_env()
    special_postgres_pw = "Pg#Pass@:/% 2026!"
    special_app_pw = "App#Pass@:/% 2026!"
    special_plat_pw = "Plat#Pass@:/% 2026!"
    special_redis_pw = "Redis#Pass@:/% 2026!"

    env["POSTGRES_PASSWORD"] = special_postgres_pw
    env["APP_DB_PASSWORD"] = special_app_pw
    env["PLATFORM_DB_PASSWORD"] = special_plat_pw
    env["REDIS_PASSWORD"] = special_redis_pw
    env["POSTGRES_HOST"] = "db-test"
    env["POSTGRES_DB"] = "clinic_test"

    settings = Settings(_env_file=None, **env)  # type: ignore[arg-type]

    mig_parsed = urlparse(settings.migration_database_url)
    app_parsed = urlparse(settings.database_url)
    plat_parsed = urlparse(settings.platform_database_url)
    redis_parsed = urlparse(settings.redis_url)

    assert mig_parsed.hostname == "db-test"
    assert mig_parsed.username == "clinic_owner"
    assert unquote(mig_parsed.password or "") == special_postgres_pw
    assert unquote(app_parsed.password or "") == special_app_pw
    assert unquote(plat_parsed.password or "") == special_plat_pw
    assert unquote(redis_parsed.password or "") == special_redis_pw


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
