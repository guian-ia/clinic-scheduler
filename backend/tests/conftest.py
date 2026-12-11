from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator

import pytest
from sqlalchemy import text

from app.config.settings import clear_settings_cache, get_settings
from app.database.session import dispose_engines, platform_sessionmaker
from tests.db_guard import assert_test_database_connection, validate_test_database_url

os.environ.setdefault("ENV", "test")

_VERIFIED_LIVE_TEST_DB = False


@pytest.fixture(autouse=True)
def _reset_settings_cache() -> Iterator[None]:
    clear_settings_cache()
    yield
    clear_settings_cache()


@pytest.fixture(autouse=True)
async def _enforce_test_database_for_integration(
    request: pytest.FixtureRequest,
) -> AsyncIterator[None]:
    """Block any integration test if URLs or live current_database() do not target db-test."""
    global _VERIFIED_LIVE_TEST_DB
    is_integration = request.node.get_closest_marker("integration") is not None
    if is_integration and os.getenv("RUN_INTEGRATION_TESTS") == "1":
        settings = get_settings()
        validate_test_database_url(settings.database_url)
        validate_test_database_url(settings.platform_database_url)
        validate_test_database_url(settings.migration_database_url)

        if not _VERIFIED_LIVE_TEST_DB:
            try:
                async with platform_sessionmaker() as session:
                    result = await session.execute(text("SELECT current_database()"))
                    current_db = str(result.scalar_one())
                assert_test_database_connection(
                    settings.platform_database_url,
                    current_db_name=current_db,
                )
                _VERIFIED_LIVE_TEST_DB = True
            finally:
                await dispose_engines()
    try:
        yield
    finally:
        if is_integration and os.getenv("RUN_INTEGRATION_TESTS") == "1":
            await dispose_engines()
