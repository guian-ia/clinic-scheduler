from __future__ import annotations

import asyncio
import sys

import redis.asyncio as aioredis
import structlog
from sqlalchemy import text

from app.config.settings import get_settings
from app.database.session import dispose_engines, get_platform_engine

logger = structlog.get_logger(__name__)


async def _verify_worker_dependencies() -> bool:
    settings = get_settings()
    redis_client = aioredis.from_url(
        settings.redis_url,
        socket_connect_timeout=2.0,
        socket_timeout=2.0,
        decode_responses=True,
    )
    try:
        async with asyncio.timeout(3.0):
            pong = await redis_client.ping()
            if not pong:
                return False
            async with get_platform_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:
        logger.warning("worker_healthcheck_failed", error_class=type(exc).__name__)
        return False
    finally:
        await redis_client.aclose()
        await dispose_engines()


def main() -> int:
    ok = asyncio.run(_verify_worker_dependencies())
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
