from __future__ import annotations

import pytest

from tests.db_guard import assert_test_database_connection, validate_test_database_url


def test_db_guard_accepts_db_test_and_clinic_test() -> None:
    host, db_name = validate_test_database_url(
        "postgresql+asyncpg://app_platform:secret@db-test:5432/clinic_test"
    )
    assert host == "db-test"
    assert db_name == "clinic_test"
    assert_test_database_connection(
        "postgresql+asyncpg://app_platform:secret@db-test:5432/clinic_test",
        current_db_name="clinic_test",
    )


@pytest.mark.parametrize(
    ("url", "current_db"),
    [
        ("postgresql+asyncpg://app_platform:secret@db:5432/clinic_scheduler", None),
        ("postgresql+asyncpg://app_platform:secret@db:5432/clinic", None),
        ("postgresql+asyncpg://app_platform:secret@db-test:5432/clinic", None),
        ("postgresql+asyncpg://app_platform:secret@db:5432/clinic_test", None),
        ("postgresql+asyncpg://app_platform:secret@db-test:5432/clinic_test", "clinic"),
    ],
)
def test_db_guard_rejects_non_test_host_or_database(
    url: str,
    current_db: str | None,
) -> None:
    with pytest.raises(RuntimeError, match="db-test"):
        assert_test_database_connection(url, current_db_name=current_db)
