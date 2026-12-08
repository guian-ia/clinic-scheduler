from __future__ import annotations

import redis.asyncio as aioredis


def create_redis_client(
    url: str,
    *,
    socket_connect_timeout: float = 3.0,
    socket_timeout: float = 3.0,
) -> aioredis.Redis:
    """Create an async Redis client with auto-closed connection pool."""
    pool: aioredis.ConnectionPool = aioredis.ConnectionPool.from_url(
        url,
        socket_connect_timeout=socket_connect_timeout,
        socket_timeout=socket_timeout,
        decode_responses=True,
    )
    return aioredis.Redis(connection_pool=pool, auto_close_connection_pool=True)
