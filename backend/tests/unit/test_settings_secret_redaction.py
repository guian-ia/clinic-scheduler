"""Tests ensuring Settings validation errors never leak secret values.

NOTE: Raw `ValidationError.errors()` includes `"input"` with raw environment values
and MUST NEVER be logged or serialized. Always use `get_settings()` (which raises
`SettingsConfigurationError` via `from None`) or `format_settings_validation_error`.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import traceback
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config.settings import (
    Settings,
    SettingsConfigurationError,
    clear_settings_cache,
    format_settings_validation_error,
    get_settings,
)

_BACKEND_ROOT = Path(__file__).resolve().parents[2]

_ENC_KEY_V1 = base64.b64encode(b"S1_ENC_KEY_SENTINEL_32_BYTES_001").decode("ascii")
_ENC_KEY_V2 = base64.b64encode(b"S2_KEYRING_SENTINEL_32_BYTES_002").decode("ascii")

_SENTINEL_TOKENS: tuple[str, ...] = (
    "SENTINEL_JWT_SECRET_DO_NOT_LEAK_001",
    _ENC_KEY_V1,
    _ENC_KEY_V2,
    "SENTINEL_POSTGRES_PASSWORD_004",
    "SENTINEL_APP_DB_PASSWORD_005",
    "SENTINEL_PLATFORM_DB_PASSWORD_006",
    "SENTINEL_REDIS_PASSWORD_007",
    "SENTINEL_DBURL_APP_008",
    "SENTINEL_DBURL_PLAT_009",
    "SENTINEL_DBURL_MIG_010",
    "SENTINEL_REDISURL_011",
    "SENTINEL_METRICS_TOKEN_012",
    "SENTINEL_SEED_PASSWORD_013",
    "SENTINEL_SMTP_PASSWORD_014",
    "SENTINEL_ASAAS_API_KEY_015",
    "SENTINEL_ASAAS_WEBHOOK_TOKEN_016",
    "SENTINEL_WHATSAPP_ACCESS_017",
    "SENTINEL_WHATSAPP_SECRET_018",
    "SENTINEL_WHATSAPP_VERIFY_019",
    "SENTINEL_TURNSTILE_SECRET_020",
    "SENTINEL_OTP_HMAC_SECRET_021",
    "SENTINEL_INVALID_ENC_KEY_099",
)


def _valid_prod_sentinel_env() -> dict[str, str]:
    return {
        "ENV": "production",
        "POSTGRES_USER": "clinic_owner",
        "POSTGRES_DB": "clinic",
        "POSTGRES_PORT": "5432",
        "CORS_ORIGINS": "https://app.clinicaexemplo.com.br",
        "JWT_SECRET": "SENTINEL_JWT_SECRET_DO_NOT_LEAK_001_MIN_64_CHARS_PADDING_1234567890",
        "OTP_HMAC_SECRET": "SENTINEL_OTP_HMAC_SECRET_021_MIN_32_CHARS_PADDING",
        "DATA_ENCRYPTION_KEY": _ENC_KEY_V1,
        "DATA_ENCRYPTION_ACTIVE_KEY_ID": "v1",
        "DATA_ENCRYPTION_KEYS": json.dumps({"v1": _ENC_KEY_V2}),
        "POSTGRES_PASSWORD": "SENTINEL_POSTGRES_PASSWORD_004",
        "APP_DB_PASSWORD": "SENTINEL_APP_DB_PASSWORD_005",
        "PLATFORM_DB_PASSWORD": "SENTINEL_PLATFORM_DB_PASSWORD_006",
        "REDIS_PASSWORD": "SENTINEL_REDIS_PASSWORD_007",
        "DATABASE_URL": (
            "postgresql+asyncpg://app_user:SENTINEL_APP_DB_PASSWORD_005@db:5432/clinic"
        ),
        "PLATFORM_DATABASE_URL": (
            "postgresql+asyncpg://app_platform:SENTINEL_PLATFORM_DB_PASSWORD_006@db:5432/clinic"
        ),
        "MIGRATION_DATABASE_URL": (
            "postgresql+asyncpg://clinic_owner:SENTINEL_POSTGRES_PASSWORD_004@db:5432/clinic"
        ),
        "REDIS_URL": "redis://:SENTINEL_REDIS_PASSWORD_007@redis:6379/0",
        "METRICS_TOKEN": "SENTINEL_METRICS_TOKEN_012",
        "SEED_PASSWORD": "SENTINEL_SEED_PASSWORD_013",
        "SMTP_PASSWORD": "SENTINEL_SMTP_PASSWORD_014",
        "ASAAS_API_KEY": "SENTINEL_ASAAS_API_KEY_015",
        "ASAAS_WEBHOOK_TOKEN": "SENTINEL_ASAAS_WEBHOOK_TOKEN_016",
        "WHATSAPP_ACCESS_TOKEN": "SENTINEL_WHATSAPP_ACCESS_017",
        "WHATSAPP_APP_SECRET": "SENTINEL_WHATSAPP_SECRET_018",
        "WHATSAPP_VERIFY_TOKEN": "SENTINEL_WHATSAPP_VERIFY_019",
        "TURNSTILE_SECRET": "SENTINEL_TURNSTILE_SECRET_020",
    }


def _assert_no_sentinels(text: str) -> None:
    for sentinel in _SENTINEL_TOKENS:
        assert sentinel not in text, f"Secret sentinel {sentinel!r} leaked!"


@pytest.fixture(autouse=True)
def _hermetic_settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for field_name in Settings.model_fields:
        monkeypatch.delenv(field_name, raising=False)
    clear_settings_cache()


def test_base_production_env_with_sentinels_is_valid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key, value in _valid_prod_sentinel_env().items():
        monkeypatch.setenv(key, value)

    settings = Settings(_env_file=None)
    assert settings.ENV == "production"
    assert settings.METRICS_TOKEN.get_secret_value() == "SENTINEL_METRICS_TOKEN_012"


@pytest.mark.parametrize(
    ("overrides", "expected_field"),
    [
        ({"METRICS_TOKEN": ""}, "METRICS_TOKEN"),
        ({"POSTGRES_PASSWORD": "change-me"}, "POSTGRES_PASSWORD"),
        ({"POSTGRES_PORT": "not-an-int"}, "POSTGRES_PORT"),
        ({"DATA_ENCRYPTION_KEY": "SENTINEL_INVALID_ENC_KEY_099"}, "DATA_ENCRYPTION_KEY"),
    ],
)
def test_settings_channels_never_leak_secret_sentinels(
    monkeypatch: pytest.MonkeyPatch,
    overrides: dict[str, str],
    expected_field: str,
) -> None:
    env = {**_valid_prod_sentinel_env(), **overrides}
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    clear_settings_cache()

    with pytest.raises(ValidationError) as val_exc_info:
        Settings(_env_file=None)

    exc = val_exc_info.value
    tb_text = "".join(traceback.format_exception(exc))
    safe_errors = json.dumps(
        exc.errors(include_input=False, include_url=False, include_context=False),
        default=str,
    )
    sanitized_msg = format_settings_validation_error(exc)

    for channel in (str(exc), repr(exc), tb_text, safe_errors, sanitized_msg):
        _assert_no_sentinels(channel)

    assert expected_field in sanitized_msg

    # get_settings() deve suprimir o contexto/causa do ValidationError original
    with pytest.raises(SettingsConfigurationError) as cfg_exc_info:
        get_settings()

    cfg_exc = cfg_exc_info.value
    assert cfg_exc.__suppress_context__ is True
    assert cfg_exc.__cause__ is None
    cfg_tb = "".join(traceback.format_exception(cfg_exc))
    _assert_no_sentinels(str(cfg_exc))
    _assert_no_sentinels(repr(cfg_exc))
    _assert_no_sentinels(cfg_tb)
    assert "ValidationError" not in cfg_tb
    assert expected_field in str(cfg_exc)


def test_get_settings_subprocess_never_leaks_sentinels_on_stderr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = {**_valid_prod_sentinel_env(), "METRICS_TOKEN": ""}
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    result = subprocess.run(
        [sys.executable, "-c", "from app.config.settings import get_settings; get_settings()"],
        cwd=_BACKEND_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    _assert_no_sentinels(result.stdout)
    _assert_no_sentinels(result.stderr)
    assert "METRICS_TOKEN" in result.stderr
