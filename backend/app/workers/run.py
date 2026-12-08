from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any, ClassVar

import structlog
from arq.connections import RedisSettings

from app.config.settings import get_settings
from app.core.logging import configure_logging
from app.database.session import dispose_engines

logger = structlog.get_logger(__name__)


async def health_ping(_ctx: dict[Any, Any], *_args: Any, **_kwargs: Any) -> str:
    """Minimal worker task verifying queue execution."""
    return "ok"


async def startup(ctx: dict[Any, Any]) -> None:
    """Initialize worker logging and runtime state."""
    settings = get_settings()
    configure_logging(settings.LOG_LEVEL)
    ctx["env"] = settings.ENV
    logger.info("worker_startup_complete", env=settings.ENV)


async def shutdown(_ctx: dict[Any, Any]) -> None:
    """Dispose database engine pools on worker exit."""
    await dispose_engines()
    logger.info("worker_shutdown_complete")


class WorkerSettings:
    """ARQ worker configuration (jobs expanded in Phase 3)."""

    functions: ClassVar[Sequence[Callable[..., Awaitable[Any]]]] = (health_ping,)
    on_startup = staticmethod(startup)
    on_shutdown = staticmethod(shutdown)
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)


def main() -> None:
    from arq import run_worker

    run_worker(
        {
            "functions": WorkerSettings.functions,
            "on_startup": startup,
            "on_shutdown": shutdown,
            "redis_settings": WorkerSettings.redis_settings,
        }
    )


if __name__ == "__main__":
    main()
