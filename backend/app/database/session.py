from __future__ import annotations

from functools import lru_cache

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config.settings import Settings, get_settings


def _build_engine(url: str, settings: Settings) -> AsyncEngine:
    return create_async_engine(
        url,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=settings.DB_POOL_TIMEOUT,
        pool_recycle=settings.DB_POOL_RECYCLE,
        pool_pre_ping=True,
        connect_args={"statement_cache_size": settings.DB_STATEMENT_CACHE_SIZE},
    )


@lru_cache(maxsize=1)
def get_tenant_engine() -> AsyncEngine:
    """AsyncEngine connected as app_user (NOSUPERUSER NOBYPASSRLS)."""
    settings = get_settings()
    return _build_engine(settings.database_url, settings)


@lru_cache(maxsize=1)
def get_platform_engine() -> AsyncEngine:
    """AsyncEngine connected as app_platform (BYPASSRLS)."""
    settings = get_settings()
    return _build_engine(settings.platform_database_url, settings)


@lru_cache(maxsize=1)
def _get_tenant_session_factory() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=get_tenant_engine(),
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


@lru_cache(maxsize=1)
def _get_platform_session_factory() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=get_platform_engine(),
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


def tenant_sessionmaker() -> AsyncSession:
    """Create an AsyncSession bound to app_user (requires set_config('app.clinic_id', ...))."""
    return _get_tenant_session_factory()()


def platform_sessionmaker() -> AsyncSession:
    """Create an AsyncSession bound to app_platform (BYPASSRLS)."""
    return _get_platform_session_factory()()


async def dispose_engines() -> None:
    """Dispose cached engines and clear factory caches (shutdown / tests)."""
    if get_tenant_engine.cache_info().currsize > 0:
        await get_tenant_engine().dispose()
    if get_platform_engine.cache_info().currsize > 0:
        await get_platform_engine().dispose()
    _get_tenant_session_factory.cache_clear()
    _get_platform_session_factory.cache_clear()
    get_tenant_engine.cache_clear()
    get_platform_engine.cache_clear()
