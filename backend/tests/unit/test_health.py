from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.v1 import health as health_module
from app.config.settings import Settings, clear_settings_cache
from app.main import create_app


def test_health_live_endpoints() -> None:
    client = TestClient(create_app(Settings(ENV="test")))
    for path in ("/health/live", "/api/v1/health/live"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}


def test_health_ready_returns_200_when_dependencies_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _ok_db() -> bool:
        return True

    async def _ok_redis(_request: object) -> bool:
        return True

    monkeypatch.setattr(health_module, "_check_database", _ok_db)
    monkeypatch.setattr(health_module, "_check_redis", _ok_redis)

    client = TestClient(create_app(Settings(ENV="test")))
    resp = client.get("/health/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}


def test_health_ready_returns_503_without_leaking_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _ok_db() -> bool:
        return True

    async def _fail_redis(_request: object) -> bool:
        return False

    monkeypatch.setattr(health_module, "_check_database", _ok_db)
    monkeypatch.setattr(health_module, "_check_redis", _fail_redis)

    client = TestClient(create_app(Settings(ENV="test")))
    resp = client.get("/health/ready")
    assert resp.status_code == 503
    assert resp.json() == {
        "status": "degraded",
        "checks": {"database": "ok", "redis": "error"},
    }


def test_metrics_requires_bearer_token_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("METRICS_TOKEN", "secret-metrics-token-123")
    clear_settings_cache()

    client = TestClient(create_app())
    assert client.get("/metrics").status_code == 403
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 403
    ok_resp = client.get(
        "/metrics",
        headers={"Authorization": "Bearer secret-metrics-token-123"},
    )
    assert ok_resp.status_code == 200
