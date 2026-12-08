from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from starlette.requests import Request

from app.api.deps import parse_user_permissions
from app.config.settings import Settings
from app.core.errors import ServiceUnavailableError
from app.main import create_app
from app.middlewares.rate_limit import SlidingWindowRateLimiter, extract_client_ip


def _make_request(*, client_host: str, xff: str | None = None) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if xff is not None:
        headers.append((b"x-forwarded-for", xff.encode("latin-1")))
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/login",
        "headers": headers,
        "client": (client_host, 12345),
        "query_string": b"",
    }
    return Request(scope)


def test_dockerfile_does_not_trust_arbitrary_forwarded_ips() -> None:
    dockerfile = (Path(__file__).resolve().parents[2] / "Dockerfile").read_text(encoding="utf-8")
    assert "--forwarded-allow-ips=*" not in dockerfile
    assert "--proxy-headers" not in dockerfile


def test_extract_client_ip_prevents_spoofing_and_parses_proxy_chain() -> None:
    trusted = ["127.0.0.1/32", "172.16.0.0/12"]

    # Direct untrusted client spoofing X-Forwarded-For must be ignored
    spoofed_req = _make_request(client_host="198.51.100.10", xff="1.2.3.4")
    assert extract_client_ip(spoofed_req, trusted) == "198.51.100.10"

    # Trusted proxy forwarding client IP alongside a spoofed leftmost header
    proxied_req = _make_request(client_host="172.20.0.2", xff="1.2.3.4, 198.51.100.10")
    assert extract_client_ip(proxied_req, trusted) == "198.51.100.10"

    # Multi-proxy chain of trusted proxies
    chain_req = _make_request(
        client_host="172.20.0.2",
        xff="1.2.3.4, 198.51.100.10, 172.20.0.5",
    )
    assert extract_client_ip(chain_req, trusted) == "198.51.100.10"


@pytest.mark.parametrize("exc_cls", [RedisConnectionError, RedisTimeoutError])
async def test_rate_limiter_raises_service_unavailable_on_redis_failure_and_recovers(
    exc_cls: type[Exception],
) -> None:
    redis_mock = SimpleNamespace(
        eval=AsyncMock(side_effect=[exc_cls("redis down"), [1, 0]]),
    )
    limiter = SlidingWindowRateLimiter(redis_mock)  # type: ignore[arg-type]

    with pytest.raises(ServiceUnavailableError) as exc_info:
        await limiter.check(key="rl:auth:login:ip:1.2.3.4", max_requests=5, window_seconds=60)
    assert exc_info.value.status_code == 503
    assert exc_info.value.error_code == "service_unavailable"

    allowed, retry_after = await limiter.check(
        key="rl:auth:login:ip:1.2.3.4",
        max_requests=5,
        window_seconds=60,
    )
    assert allowed is True
    assert retry_after == 0


def test_service_unavailable_returns_problem_json_503() -> None:
    app = create_app(settings=Settings(ENV="test"))
    router = APIRouter()

    @router.get("/_test/redis-down")
    async def _redis_down() -> None:
        raise ServiceUnavailableError("Serviço temporariamente indisponível.")

    app.include_router(router)
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/_test/redis-down", headers={"X-Request-ID": "req-redis-503-test"})
    assert resp.status_code == 503
    assert resp.headers["content-type"].startswith("application/problem+json")
    body = resp.json()
    assert body["code"] == "service_unavailable"
    assert body["status"] == 503
    assert body["request_id"] == "req-redis-503-test"


def test_parse_user_permissions_requires_strict_booleans() -> None:
    raw = {
        "can_manage_schedule": True,
        "can_view_reports": False,
        "string_false": "false",
        "string_true": "true",
        "int_one": 1,
        "none_val": None,
        "list_val": ["true"],
    }
    parsed = parse_user_permissions(raw)
    assert parsed == {
        "can_manage_schedule": True,
        "can_view_reports": False,
    }
    assert parse_user_permissions(None) == {}
    assert parse_user_permissions(["not-a-dict"]) == {}
