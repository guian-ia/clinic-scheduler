from __future__ import annotations

import os
import uuid
import warnings

import pytest
import redis.asyncio as aioredis

from app.config.settings import get_settings
from app.main import create_app, lifespan

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_INTEGRATION_TESTS") != "1",
        reason="Set RUN_INTEGRATION_TESTS=1 with Docker Postgres/Redis running.",
    ),
]


async def test_redis_pool_closed_on_real_app_lifespan_shutdown_without_warnings() -> None:
    """Verify Redis.from_pool closes TCP connections on lifespan shutdown with zero warnings."""
    settings = get_settings()
    monitor = aioredis.Redis.from_url(settings.redis_url, decode_responses=True)
    probe_name = f"lifespan_probe_{uuid.uuid4().hex[:8]}"

    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", DeprecationWarning)
            app = create_app(settings)
            async with lifespan(app):
                client: aioredis.Redis = app.state.redis
                assert client.connection_pool is not None
                await client.client_setname(probe_name)
                assert await client.ping() is True
                names_during = [c.get("name") for c in await monitor.client_list()]
                assert probe_name in names_during

            # Shutdown complete -> connection must be closed on Redis server
            names_after = [c.get("name") for c in await monitor.client_list()]
            assert probe_name not in names_after

            # Idempotent second close must not raise
            await client.aclose()

        redis_warnings = [w for w in caught if "redis" in str(w.filename)]
        assert redis_warnings == []
    finally:
        await monitor.aclose()
