from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, date, datetime, time
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import select, text

from app.config.settings import get_settings
from app.core.appointments import AppointmentStatus, local_wall_time_to_utc
from app.core.clock import FixedClock, get_booking_clock
from app.core.rbac import Role
from app.core.security import hash_password
from app.database.redis import create_redis_client
from app.database.session import dispose_engines, platform_sessionmaker
from app.main import create_app
from app.models import (
    Appointment,
    AppointmentStatusHistory,
    AuditLog,
    Clinic,
    Patient,
    Plan,
    Professional,
    ProfessionalService,
    Service,
    User,
    WorkingHour,
)
from app.services.availability import build_professional_version_key

_BACKEND_ROOT = Path(__file__).resolve().parents[2]

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_INTEGRATION_TESTS") != "1",
        reason="Set RUN_INTEGRATION_TESTS=1 with Docker Postgres/Redis running.",
    ),
]


@pytest.fixture(scope="module")
def _ensure_migrated_schema() -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=_BACKEND_ROOT,
        check=True,
    )


@pytest.fixture(autouse=True)
async def _clear_redis() -> AsyncGenerator[None, None]:
    redis_url = get_settings().REDIS_URL
    if redis_url is not None:
        redis = create_redis_client(redis_url.get_secret_value())
        try:
            keys = [key async for key in redis.scan_iter(match="rl:auth:*")]
            keys.extend([key async for key in redis.scan_iter(match="avail:*")])
            if keys:
                await redis.delete(*keys)
        finally:
            await redis.aclose()
    try:
        yield
    finally:
        await dispose_engines()


async def _seed_clinic() -> dict[str, str]:
    suffix = uuid.uuid4().hex[:8]
    password = "SenhaForte#2026"
    pw_hash = hash_password(password)
    plan_id = uuid.uuid4()
    clinic_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    recep_ok_id = uuid.uuid4()
    recep_no_cancel_id = uuid.uuid4()
    prof1_user_id = uuid.uuid4()
    prof2_user_id = uuid.uuid4()
    prof1_id = uuid.uuid4()
    prof2_id = uuid.uuid4()
    svc_id = uuid.uuid4()
    pat_id = uuid.uuid4()

    async with platform_sessionmaker() as session, session.begin():
        session.add(Plan(id=plan_id, name=f"plan-3c33-{suffix}", price_cents=19900))
        await session.flush()
        session.add(
            Clinic(
                id=clinic_id,
                slug=f"c3c33-{suffix}",
                name="Clínica 3C.3.3",
                timezone="America/Sao_Paulo",
                min_booking_notice_minutes=0,
                booking_horizon_days=90,
                slot_step_minutes=15,
                plan_id=plan_id,
                status="ativa",
            )
        )
        await session.flush()
        session.add_all(
            [
                User(
                    id=admin_id,
                    clinic_id=clinic_id,
                    email=f"admin-{suffix}@clinica.dev",
                    password_hash=pw_hash,
                    full_name="Admin",
                    role=Role.CLINIC_ADMIN.value,
                    active=True,
                ),
                User(
                    id=recep_ok_id,
                    clinic_id=clinic_id,
                    email=f"recep-ok-{suffix}@clinica.dev",
                    password_hash=pw_hash,
                    full_name="Recepção OK",
                    role=Role.RECEPTIONIST.value,
                    permissions={"can_cancel_appointments": True},
                    active=True,
                ),
                User(
                    id=recep_no_cancel_id,
                    clinic_id=clinic_id,
                    email=f"recep-no-{suffix}@clinica.dev",
                    password_hash=pw_hash,
                    full_name="Recepção Sem Cancel",
                    role=Role.RECEPTIONIST.value,
                    permissions={"can_cancel_appointments": False},
                    active=True,
                ),
                User(
                    id=prof1_user_id,
                    clinic_id=clinic_id,
                    email=f"prof1-{suffix}@clinica.dev",
                    password_hash=pw_hash,
                    full_name="Dra. Helena",
                    role=Role.PROFESSIONAL.value,
                    active=True,
                ),
                User(
                    id=prof2_user_id,
                    clinic_id=clinic_id,
                    email=f"prof2-{suffix}@clinica.dev",
                    password_hash=pw_hash,
                    full_name="Dr. Rafael",
                    role=Role.PROFESSIONAL.value,
                    active=True,
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                Professional(
                    id=prof1_id,
                    clinic_id=clinic_id,
                    user_id=prof1_user_id,
                    display_name="Dra. Helena",
                    active=True,
                ),
                Professional(
                    id=prof2_id,
                    clinic_id=clinic_id,
                    user_id=prof2_user_id,
                    display_name="Dr. Rafael",
                    active=True,
                ),
            ]
        )
        await session.flush()
        session.add(
            Service(
                id=svc_id,
                clinic_id=clinic_id,
                name="Consulta 30",
                duration_minutes=30,
                buffer_minutes=0,
                price_cents=20000,
                active=True,
            )
        )
        await session.flush()
        session.add_all(
            [
                ProfessionalService(
                    clinic_id=clinic_id, professional_id=prof1_id, service_id=svc_id
                ),
                Patient(
                    id=pat_id,
                    clinic_id=clinic_id,
                    full_name="Paciente Teste",
                    phone_e164="+5511999990001",
                ),
            ]
        )
        for weekday in range(7):
            session.add(
                WorkingHour(
                    clinic_id=clinic_id,
                    professional_id=prof1_id,
                    weekday=weekday,
                    start_time=time(7, 0),
                    end_time=time(19, 0),
                )
            )

    return {
        "clinic_id": str(clinic_id),
        "admin_email": f"admin-{suffix}@clinica.dev",
        "recep_ok_email": f"recep-ok-{suffix}@clinica.dev",
        "recep_no_email": f"recep-no-{suffix}@clinica.dev",
        "prof1_email": f"prof1-{suffix}@clinica.dev",
        "prof2_email": f"prof2-{suffix}@clinica.dev",
        "password": password,
        "prof1_id": str(prof1_id),
        "svc_id": str(svc_id),
        "pat_id": str(pat_id),
    }


async def _login(client: AsyncClient, email: str, password: str) -> str:
    res = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200
    return str(res.json()["access_token"])


async def _create_appt(
    client: AsyncClient,
    token: str,
    seeded: dict[str, str],
    slot_hour: int,
) -> str:
    slot = local_wall_time_to_utc(date(2027, 6, 7), time(slot_hour, 0), "America/Sao_Paulo")
    res = await client.post(
        "/api/v1/appointments",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "patient_id": seeded["pat_id"],
            "professional_id": seeded["prof1_id"],
            "service_id": seeded["svc_id"],
            "starts_at": slot.isoformat(),
        },
    )
    assert res.status_code == 201
    return str(res.json()["id"])


async def test_status_lifecycle_cancel_history_audit_and_cache_invalidation(
    _ensure_migrated_schema: None,
) -> None:
    clinic_a = await _seed_clinic()
    clinic_b = await _seed_clinic()
    clock = FixedClock(datetime(2027, 6, 7, 10, 0, tzinfo=UTC))
    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: clock

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        tok_admin = await _login(client, clinic_a["admin_email"], clinic_a["password"])
        tok_recep = await _login(client, clinic_a["recep_ok_email"], clinic_a["password"])
        tok_recep_no = await _login(client, clinic_a["recep_no_email"], clinic_a["password"])
        tok_prof1 = await _login(client, clinic_a["prof1_email"], clinic_a["password"])
        tok_prof2 = await _login(client, clinic_a["prof2_email"], clinic_a["password"])
        tok_b = await _login(client, clinic_b["admin_email"], clinic_b["password"])

        appt_1 = await _create_appt(client, tok_admin, clinic_a, 9)
        appt_2 = await _create_appt(client, tok_admin, clinic_a, 11)

        redis = create_redis_client(get_settings().redis_url)
        try:
            ver_key = build_professional_version_key(
                uuid.UUID(clinic_a["clinic_id"]),
                uuid.UUID(clinic_a["prof1_id"]),
            )
            ver_before_confirm = int((await redis.get(ver_key)) or 0)

            # 1. pendente -> confirmado (does NOT release slot, does NOT bump prof cache)
            r_conf = await client.post(
                f"/api/v1/appointments/{appt_1}/status",
                headers={"Authorization": f"Bearer {tok_admin}"},
                json={"to_status": "confirmado"},
            )
            assert r_conf.status_code == 200
            assert r_conf.json()["status"] == "confirmado"
            assert int((await redis.get(ver_key)) or 0) == ver_before_confirm

            # 2. Repeat transition -> 422 invalid_status_transition
            r_repeat = await client.post(
                f"/api/v1/appointments/{appt_1}/status",
                headers={"Authorization": f"Bearer {tok_admin}"},
                json={"to_status": "confirmado"},
            )
            assert r_repeat.status_code == 422
            assert r_repeat.json()["code"] == "invalid_status_transition"

            # 3. confirmado -> aguardando_atendimento (receptionist check-in)
            r_checkin = await client.post(
                f"/api/v1/appointments/{appt_1}/status",
                headers={"Authorization": f"Bearer {tok_recep}"},
                json={"to_status": "aguardando_atendimento"},
            )
            assert r_checkin.status_code == 200

            # 4. Colleague prof2 blocked (403)
            r_colleague = await client.post(
                f"/api/v1/appointments/{appt_1}/status",
                headers={"Authorization": f"Bearer {tok_prof2}"},
                json={"to_status": "em_atendimento"},
            )
            assert r_colleague.status_code == 403

            # 5. Owner prof1 -> em_atendimento -> concluido
            r_start = await client.post(
                f"/api/v1/appointments/{appt_1}/status",
                headers={"Authorization": f"Bearer {tok_prof1}"},
                json={"to_status": "em_atendimento"},
            )
            assert r_start.status_code == 200
            r_done = await client.post(
                f"/api/v1/appointments/{appt_1}/status",
                headers={"Authorization": f"Bearer {tok_prof1}"},
                json={"to_status": "concluido"},
            )
            assert r_done.status_code == 200

            # 6. Terminal state cannot be cancelled (422)
            r_cancel_done = await client.post(
                f"/api/v1/appointments/{appt_1}/cancel",
                headers={"Authorization": f"Bearer {tok_admin}"},
                json={"reason": "Tentativa após conclusão"},
            )
            assert r_cancel_done.status_code == 422
            assert r_cancel_done.json()["code"] == "invalid_status_transition"

            # 7. Cancel appt_2: cross-tenant 404, no-permission 403, missing reason 422, valid 200
            assert (
                await client.post(
                    f"/api/v1/appointments/{appt_2}/cancel",
                    headers={"Authorization": f"Bearer {tok_b}"},
                    json={"reason": "Outro tenant"},
                )
            ).status_code == 404
            assert (
                await client.post(
                    f"/api/v1/appointments/{uuid.uuid4()}/status",
                    headers={"Authorization": f"Bearer {tok_admin}"},
                    json={"to_status": "confirmado"},
                )
            ).status_code == 404
            assert (
                await client.post(
                    f"/api/v1/appointments/{appt_2}/cancel",
                    headers={"Authorization": f"Bearer {tok_recep_no}"},
                    json={"reason": "Sem permissão"},
                )
            ).status_code == 403
            assert (
                await client.post(
                    f"/api/v1/appointments/{appt_2}/status",
                    headers={"Authorization": f"Bearer {tok_admin}"},
                    json={"to_status": "cancelado"},
                )
            ).status_code == 422

            r_cancel = await client.post(
                f"/api/v1/appointments/{appt_2}/cancel",
                headers={"Authorization": f"Bearer {tok_recep}"},
                json={"reason": "Paciente solicitou cancelamento"},
            )
            assert r_cancel.status_code == 200
            assert r_cancel.json()["status"] == "cancelado"
            assert r_cancel.json()["cancelled_reason"] == "Paciente solicitou cancelamento"
            assert int((await redis.get(ver_key)) or 0) > ver_before_confirm
        finally:
            await redis.aclose()

        # Verify history & audit persistence
        async with platform_sessionmaker() as session:
            hist_rows = (
                await session.execute(
                    select(AppointmentStatusHistory)
                    .where(AppointmentStatusHistory.appointment_id == uuid.UUID(appt_1))
                    .order_by(AppointmentStatusHistory.id.asc())
                )
            ).scalars().all()
            assert [h.to_status for h in hist_rows] == [
                "pendente",
                "confirmado",
                "aguardando_atendimento",
                "em_atendimento",
                "concluido",
            ]
            audits = (
                await session.execute(
                    select(AuditLog).where(
                        AuditLog.entity == "appointment",
                        AuditLog.entity_id == uuid.UUID(appt_2),
                        AuditLog.action == "appointment.cancelled",
                    )
                )
            ).scalars().all()
            assert len(audits) == 1
            assert "Paciente Teste" not in str(audits[0].after)


async def test_concurrent_status_transitions_only_one_wins_and_rollback_on_audit_failure(
    _ensure_migrated_schema: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded = await _seed_clinic()
    clock = FixedClock(datetime(2027, 6, 7, 10, 0, tzinfo=UTC))
    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: clock

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        tok_admin = await _login(client, seeded["admin_email"], seeded["password"])
        appt_id = await _create_appt(client, tok_admin, seeded, 13)

        # 1. Concurrent transitions on same appointment -> one 200, one 422
        r1, r2 = await asyncio.gather(
            client.post(
                f"/api/v1/appointments/{appt_id}/status",
                headers={"Authorization": f"Bearer {tok_admin}"},
                json={"to_status": "confirmado"},
            ),
            client.post(
                f"/api/v1/appointments/{appt_id}/status",
                headers={"Authorization": f"Bearer {tok_admin}"},
                json={"to_status": "confirmado"},
            ),
        )
        assert sorted([r1.status_code, r2.status_code]) == [200, 422]

        # 2. Rollback when audit fails during transition
        async def _boom(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("Simulated audit failure")

        monkeypatch.setattr("app.services.bookings.AuditService.record", _boom)
        with pytest.raises(RuntimeError, match="Simulated audit failure"):
            await client.post(
                f"/api/v1/appointments/{appt_id}/cancel",
                headers={"Authorization": f"Bearer {tok_admin}"},
                json={"reason": "Deve sofrer rollback"},
            )

        async with platform_sessionmaker() as session:
            row = (
                await session.execute(
                    select(Appointment).where(Appointment.id == uuid.UUID(appt_id))
                )
            ).scalar_one()
            assert row.status == AppointmentStatus.CONFIRMADO.value
            assert row.cancelled_reason is None


async def test_redis_fallback_during_cancel_still_commits_db_and_suspended_blocked(
    _ensure_migrated_schema: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded = await _seed_clinic()
    clock = FixedClock(datetime(2027, 6, 7, 10, 0, tzinfo=UTC))
    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: clock

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        tok = await _login(client, seeded["admin_email"], seeded["password"])
        appt_1 = await _create_appt(client, tok, seeded, 15)
        appt_2 = await _create_appt(client, tok, seeded, 16)

        async def _redis_down(*_args: object, **_kwargs: object) -> int:
            raise RedisConnectionError("Redis offline")

        if app.state.redis is not None:
            monkeypatch.setattr(app.state.redis, "incr", _redis_down)

        r_cancel = await client.post(
            f"/api/v1/appointments/{appt_1}/cancel",
            headers={"Authorization": f"Bearer {tok}"},
            json={"reason": "Cancelamento com Redis fora do ar"},
        )
        assert r_cancel.status_code == 200
        assert r_cancel.json()["status"] == "cancelado"

        async with platform_sessionmaker() as session, session.begin():
            await session.execute(
                text("UPDATE clinics SET status = 'suspensa' WHERE id = :cid"),
                {"cid": uuid.UUID(seeded["clinic_id"])},
            )
        r_susp = await client.post(
            f"/api/v1/appointments/{appt_2}/status",
            headers={"Authorization": f"Bearer {tok}"},
            json={"to_status": "confirmado"},
        )
        assert r_susp.status_code == 403
        assert r_susp.json()["code"] == "clinic_suspended"
