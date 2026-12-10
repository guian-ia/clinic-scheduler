from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

import pytest

from app.config.settings import Settings, clear_settings_cache
from scripts.seed_dev import main, resolve_seed_password, validate_seed_environment
from tests.unit.test_settings import _valid_prod_env

_BACKEND_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _hermetic_seed_guard_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for field_name in Settings.model_fields:
        monkeypatch.delenv(field_name, raising=False)
    monkeypatch.delenv("SEED_PASSWORD", raising=False)
    clear_settings_cache()


def _valid_prod_env_with_urls(blocked_env: str) -> dict[str, str]:
    env = _valid_prod_env()
    env["ENV"] = blocked_env
    pg_pw = quote(env["POSTGRES_PASSWORD"], safe="")
    app_pw = quote(env["APP_DB_PASSWORD"], safe="")
    plat_pw = quote(env["PLATFORM_DB_PASSWORD"], safe="")
    redis_pw = quote(env["REDIS_PASSWORD"], safe="")
    env["MIGRATION_DATABASE_URL"] = (
        f"postgresql+asyncpg://{env['POSTGRES_USER']}:{pg_pw}@db:5432/{env['POSTGRES_DB']}"
    )
    env["DATABASE_URL"] = (
        f"postgresql+asyncpg://app_user:{app_pw}@db:5432/{env['POSTGRES_DB']}"
    )
    env["PLATFORM_DATABASE_URL"] = (
        f"postgresql+asyncpg://app_platform:{plat_pw}@db:5432/{env['POSTGRES_DB']}"
    )
    env["REDIS_URL"] = f"redis://:{redis_pw}@redis:6379/0"
    return env


@pytest.mark.parametrize("blocked_env", ["production", "staging"])
def test_seed_dev_guard_refuses_valid_non_dev_settings_without_touching_db(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    blocked_env: str,
) -> None:
    env = _valid_prod_env_with_urls(blocked_env)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("SEED_PASSWORD", "DevSeed#2026Seguro")
    clear_settings_cache()

    # Garante que Settings e valido e nao falha antes da guarda
    valid_settings = Settings(_env_file=None, **env)  # type: ignore[arg-type]
    assert blocked_env == valid_settings.ENV

    called = False

    def _fail_if_called() -> None:
        nonlocal called
        called = True
        raise AssertionError("Database engine must never be touched outside dev/test")

    monkeypatch.setattr("scripts.seed_dev.platform_sessionmaker", _fail_if_called)

    with pytest.raises(RuntimeError, match=r"development|test"):
        validate_seed_environment(valid_settings)

    exit_code = main()
    captured = capsys.readouterr()

    assert exit_code != 0
    assert not called
    assert "DevSeed#2026Seguro" not in captured.out
    assert "DevSeed#2026Seguro" not in captured.err


@pytest.mark.parametrize("blocked_env", ["production", "staging"])
def test_seed_dev_entrypoint_refuses_even_when_settings_fails(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    blocked_env: str,
) -> None:
    monkeypatch.setenv("ENV", blocked_env)
    monkeypatch.setenv("SEED_PASSWORD", "DevSeed#2026Seguro")
    monkeypatch.delenv("METRICS_TOKEN", raising=False)
    clear_settings_cache()

    called = False

    def _fail_if_called() -> None:
        nonlocal called
        called = True
        raise AssertionError("Database engine must never be touched outside dev/test")

    monkeypatch.setattr("scripts.seed_dev.platform_sessionmaker", _fail_if_called)

    exit_code = main()
    captured = capsys.readouterr()

    assert exit_code != 0
    assert not called
    assert "DevSeed#2026Seguro" not in captured.out
    assert "DevSeed#2026Seguro" not in captured.err


@pytest.mark.parametrize("blocked_env", ["production", "staging"])
def test_seed_dev_cli_module_refuses_non_dev(
    monkeypatch: pytest.MonkeyPatch,
    blocked_env: str,
) -> None:
    env = _valid_prod_env_with_urls(blocked_env)
    env["SEED_PASSWORD"] = "DevSeed#2026Seguro"
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    result = subprocess.run(
        [sys.executable, "-m", "scripts.seed_dev"],
        cwd=_BACKEND_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "DevSeed#2026Seguro" not in result.stdout
    assert "DevSeed#2026Seguro" not in result.stderr


def test_seed_dev_validates_seed_password_strength_without_leaking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SEED_PASSWORD", "curta123")
    with pytest.raises(ValueError, match="10"):
        resolve_seed_password()

    monkeypatch.setenv("SEED_PASSWORD", "DevSeed#2026Seguro")
    assert resolve_seed_password() == "DevSeed#2026Seguro"


def test_valid_prod_env_accepts_urls_built_with_quote_safe_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = _valid_prod_env_with_urls("production")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    settings = Settings(_env_file=None)
    assert settings.ENV == "production"
    assert settings.POSTGRES_PASSWORD.get_secret_value() == "ProdOwnerPassword#2026!"
