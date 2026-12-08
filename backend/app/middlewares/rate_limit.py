from __future__ import annotations

import ipaddress
import time
import uuid
from collections.abc import Sequence

import redis.asyncio as aioredis
import structlog
from fastapi import Request
from redis.exceptions import RedisError

from app.core.errors import RateLimitError, ServiceUnavailableError

logger = structlog.get_logger(__name__)

# Atomic Redis sliding-window rate limit script:
# KEYS[1] = sorted set key
# ARGV[1] = current timestamp (ms)
# ARGV[2] = window start timestamp (ms)
# ARGV[3] = max allowed requests
# ARGV[4] = window duration (ms)
# ARGV[5] = unique member id
_SLIDING_WINDOW_LUA = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, tonumber(ARGV[2]))
local count = redis.call('ZCARD', KEYS[1])
if count >= tonumber(ARGV[3]) then
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  local retry_ms = tonumber(ARGV[4])
  if oldest[2] then
    retry_ms = tonumber(oldest[2]) + tonumber(ARGV[4]) - tonumber(ARGV[1])
  end
  if retry_ms < 1000 then
    retry_ms = 1000
  end
  return {0, math.ceil(retry_ms / 1000)}
end
redis.call('ZADD', KEYS[1], tonumber(ARGV[1]), ARGV[5])
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[4]))
return {1, 0}
"""


def _is_trusted_proxy(
    ip_str: str,
    trusted_networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str.strip())
    except ValueError:
        return False
    return any(addr in net for net in trusted_networks)


def extract_client_ip(request: Request, trusted_proxies: Sequence[str]) -> str:
    """Resolve client IP, honoring X-Forwarded-For only from configured trusted proxies."""
    peer_ip = request.client.host if request.client is not None else "unknown"
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for entry in trusted_proxies:
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            continue

    if not networks or not _is_trusted_proxy(peer_ip, networks):
        return peer_ip

    xff = request.headers.get("x-forwarded-for", "")
    if not xff:
        return peer_ip

    candidates = [part.strip() for part in xff.split(",") if part.strip()]
    for candidate in reversed(candidates):
        if not _is_trusted_proxy(candidate, networks):
            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                return peer_ip
    return peer_ip


class SlidingWindowRateLimiter:
    """Generic Redis sliding-window rate limiter."""

    def __init__(self, redis_client: aioredis.Redis) -> None:
        self._redis = redis_client

    async def check(
        self,
        *,
        key: str,
        max_requests: int,
        window_seconds: int,
        now_ms: int | None = None,
    ) -> tuple[bool, int]:
        current_ms = now_ms if now_ms is not None else int(time.time() * 1000)
        window_ms = window_seconds * 1000
        window_start_ms = current_ms - window_ms
        member = f"{current_ms}:{uuid.uuid4().hex}"

        try:
            result = await self._redis.eval(  # type: ignore[misc]
                _SLIDING_WINDOW_LUA,
                1,
                key,
                str(current_ms),
                str(window_start_ms),
                str(max_requests),
                str(window_ms),
                member,
            )
        except RedisError as exc:
            logger.error(
                "rate_limiter_redis_unavailable",
                error_class=type(exc).__name__,
                key_prefix=key.rsplit(":", 1)[0],
            )
            raise ServiceUnavailableError(
                "Serviço temporariamente indisponível. Tente novamente em instantes."
            ) from exc
        allowed = int(result[0]) == 1
        retry_after = int(result[1])
        return allowed, retry_after

    async def enforce(
        self,
        *,
        key: str,
        max_requests: int,
        window_seconds: int,
        now_ms: int | None = None,
    ) -> None:
        allowed, retry_after = await self.check(
            key=key,
            max_requests=max_requests,
            window_seconds=window_seconds,
            now_ms=now_ms,
        )
        if not allowed:
            raise RateLimitError(
                "Muitas requisições em sequência. Aguarde antes de tentar novamente.",
                headers={"Retry-After": str(max(1, retry_after))},
            )
