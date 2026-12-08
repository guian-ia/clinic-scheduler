from __future__ import annotations

from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError

from app.config.settings import Settings
from app.core.errors import (
    EXCLUSION_VIOLATION,
    ClinicSuspendedError,
    PastDateError,
    PlanLimitError,
    SlotUnavailableError,
    extract_pg_sqlstate,
)
from app.core.logging import scrub_sensitive_data
from app.main import create_app


class _SamplePayload(BaseModel):
    count: int


def _build_test_app(*, env: str = "test") -> TestClient:
    settings = Settings(ENV=env)  # type: ignore[arg-type]
    app = create_app(settings=settings)
    test_router = APIRouter()

    @test_router.get("/_test/slot-conflict")
    async def _slot_conflict() -> None:
        raise SlotUnavailableError("Horário já reservado.")

    @test_router.get("/_test/past-date")
    async def _past_date() -> None:
        raise PastDateError("Não é possível agendar no passado.")

    @test_router.get("/_test/plan-limit")
    async def _plan_limit() -> None:
        raise PlanLimitError("Limite de profissionais atingido.")

    @test_router.get("/_test/suspended")
    async def _suspended() -> None:
        raise ClinicSuspendedError("Clínica suspensa.")

    @test_router.get("/_test/crash")
    async def _crash() -> None:
        raise RuntimeError("secret db dsn postgresql://user:pass@db:5432/clinic")

    @test_router.post("/_test/validate")
    async def _validate(payload: _SamplePayload) -> dict[str, int]:
        return {"count": payload.count}

    app.include_router(test_router)
    return TestClient(app, raise_server_exceptions=False)


def test_problem_json_domain_errors_and_no_stack_trace_leak() -> None:
    client = _build_test_app()

    resp_409 = client.get("/_test/slot-conflict")
    assert resp_409.status_code == 409
    assert resp_409.headers["content-type"].startswith("application/problem+json")
    assert resp_409.json()["code"] == "slot_unavailable"
    assert resp_409.json()["request_id"]

    assert client.get("/_test/past-date").status_code == 422
    assert client.get("/_test/plan-limit").status_code == 402
    assert client.get("/_test/suspended").status_code == 403

    resp_500 = client.get("/_test/crash")
    assert resp_500.status_code == 500
    assert resp_500.headers["content-type"].startswith("application/problem+json")
    body = resp_500.json()
    assert body["code"] == "internal_error"
    assert "postgresql://" not in resp_500.text
    assert "pass" not in resp_500.text


def test_validation_error_returns_problem_json() -> None:
    client = _build_test_app()
    resp = client.post("/_test/validate", json={"count": "invalid-int"})
    assert resp.status_code == 422
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert resp.json()["code"] == "validation_error"
    assert resp.json()["errors"][0]["field"] == "body.count"


def test_request_id_and_security_headers() -> None:
    client = _build_test_app()
    valid_rid = "req-12345678-abcd"
    resp = client.get("/health/live", headers={"X-Request-ID": valid_rid})
    assert resp.headers["x-request-id"] == valid_rid
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'none'" in resp.headers["content-security-policy"]

    # Reject log-injection attempt in X-Request-ID
    bad_resp = client.get("/health/live", headers={"X-Request-ID": "bad id with spaces!"})
    assert bad_resp.headers["x-request-id"] != "bad id with spaces!"
    assert len(bad_resp.headers["x-request-id"]) == 32


def test_scrub_sensitive_data_redacts_pii_and_urls() -> None:
    event = {
        "event": "test_event",
        "phone_e164": "+5511999990001",
        "email": "paciente@exemplo.dev",
        "token": "raw-secret-token",
        "nested": {"birth_date": "1990-01-01", "safe": "ok"},
        "msg": "failed connecting to postgresql+asyncpg://app_user:supersecret@db:5432/clinic",
    }
    cleaned = scrub_sensitive_data(None, "info", event)
    assert cleaned["phone_e164"] == "[REDACTED]"
    assert cleaned["email"] == "[REDACTED]"
    assert cleaned["token"] == "[REDACTED]"
    assert cleaned["nested"] == {"birth_date": "[REDACTED]", "safe": "ok"}
    assert "supersecret" not in str(cleaned["msg"])


def test_extract_pg_sqlstate_checks_sqlstate_and_pgcode() -> None:
    class _FakeOrigSqlstate(Exception):
        sqlstate = EXCLUSION_VIOLATION

    class _FakeOrigPgcode(Exception):
        pgcode = EXCLUSION_VIOLATION

    err1 = IntegrityError("stmt", {}, _FakeOrigSqlstate())
    err2 = IntegrityError("stmt", {}, _FakeOrigPgcode())
    assert extract_pg_sqlstate(err1) == EXCLUSION_VIOLATION
    assert extract_pg_sqlstate(err2) == EXCLUSION_VIOLATION
