from __future__ import annotations

from collections.abc import AsyncIterator

import redis.asyncio as aioredis
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import get_settings
from app.database.session import platform_sessionmaker


async def get_platform_session() -> AsyncIterator[AsyncSession]:
    """Yield an AsyncSession bound to app_platform (BYPASSRLS)."""
    async with platform_sessionmaker() as session:
        async with session.begin():
            yield session


def get_redis_client(request: Request) -> aioredis.Redis:
    """Return shared async Redis client stored in app.state, or construct one on demand."""
    client: aioredis.Redis | None = getattr(request.app.state, "redis", None)
    if client is None:
        settings = get_settings()
        client = aioredis.from_url(settings.redis_url, decode_responses=True)
        request.app.state.redis = client
    return client
