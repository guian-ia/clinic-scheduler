from __future__ import annotations

import pytest

from app.config.settings import Settings
from scripts.seed_dev import main, resolve_seed_password, validate_seed_environment


@pytest.mark.parametrize("blocked_env", ["production", "staging"])
def test_seed_dev_refuses_non_dev_environments_without_touching_db(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    blocked_env: str,
) -> None:
    monkeypatch.setenv("ENV", blocked_env)
    monkeypatch.setenv("SEED_PASSWORD", "DevSeed#2026Seguro")

    called = False

    def _fail_if_called() -> None:
        nonlocal called
        called = True
        raise AssertionError("Database engine must never be touched outside dev/test")

    monkeypatch.setattr("scripts.seed_dev.platform_sessionmaker", _fail_if_called)

    with pytest.raises(RuntimeError, match="development|test"):
        validate_seed_environment(Settings(ENV=blocked_env))  # type: ignore[arg-type]

    exit_code = main()
    captured = capsys.readouterr()

    assert exit_code != 0
    assert not called
    assert "DevSeed#2026Seguro" not in captured.out
    assert "DevSeed#2026Seguro" not in captured.err


def test_seed_dev_validates_seed_password_strength_without_leaking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SEED_PASSWORD", "curta123")
    with pytest.raises(ValueError, match="10"):
        resolve_seed_password()

    monkeypatch.setenv("SEED_PASSWORD", "DevSeed#2026Seguro")
    assert resolve_seed_password() == "DevSeed#2026Seguro"
