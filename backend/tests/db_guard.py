from __future__ import annotations

from urllib.parse import urlparse

EXPECTED_TEST_DB_HOST = "db-test"
EXPECTED_TEST_DB_NAME = "clinic_test"


def validate_test_database_url(
    url: str,
    *,
    expected_host: str = EXPECTED_TEST_DB_HOST,
    expected_db: str = EXPECTED_TEST_DB_NAME,
) -> tuple[str, str]:
    """Ensure an integration DB URL targets the isolated test service and database."""
    parsed = urlparse(url)
    host = parsed.hostname or ""
    db_name = parsed.path.lstrip("/")
    if host != expected_host or db_name != expected_db:
        raise RuntimeError(
            "Recusando executar testes de integração fora do banco de teste: "
            f"host encontrado={host!r}, banco encontrado={db_name!r}; "
            f"esperado host={expected_host!r} e banco={expected_db!r}."
        )
    return host, db_name


def assert_test_database_connection(
    url: str,
    *,
    current_db_name: str | None = None,
    expected_host: str = EXPECTED_TEST_DB_HOST,
    expected_db: str = EXPECTED_TEST_DB_NAME,
) -> None:
    """Validate both the resolved connection URL and live current_database() name."""
    validate_test_database_url(url, expected_host=expected_host, expected_db=expected_db)
    if current_db_name is not None and current_db_name != expected_db:
        raise RuntimeError(
            "Recusando executar testes de integração fora do banco de teste: "
            f"current_database()={current_db_name!r}; esperado {expected_db!r} "
            f"no host {expected_host!r}."
        )
