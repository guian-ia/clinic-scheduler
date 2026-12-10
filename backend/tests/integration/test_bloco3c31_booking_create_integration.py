from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, time, timedelta
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text

from app.config.settings import get_settings
from app.core.appointments import AppointmentStatus, local_wall_time_to_utc
from app.core.clock import FixedClock, get_booking_clock
from app.core.rbac import Role
from app.core.security import hash_password
from app.database.redis import create_redis_client
from app.database.session import dispose_engines, platform_sessionmaker, tenant_sessionmaker
from app.main import create_app
from app.models import (
    Appointment,
    AppointmentStatusHistory,
    AuditLog,
    Clinic,
    IdempotencyKey,
    Patient,
    Plan,
    Professional,
    ProfessionalService,
    Room,
    Service,
    User,
    WorkingHour,
)
from app.services.availability import build_clinic_version_key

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


async def _seed_booking_clinic(
    *,
    timezone_name: str = "America/Sao_Paulo",
    min_notice_minutes: int = 60,
    horizon_days: int = 60,
    slot_step_minutes: int = 15,
) -> dict[str, str]:
    suffix = uuid.uuid4().hex[:8]
    password = "SenhaForte#2026"
    pw_hash = hash_password(password)
    plan_id = uuid.uuid4()
    clinic_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    recep_ok_id = uuid.uuid4()
    recep_no_walkin_id = uuid.uuid4()
    prof1_id = uuid.uuid4()
    prof2_id = uuid.uuid4()
    svc_id = uuid.uuid4()
    svc_unoffered_id = uuid.uuid4()
    room_id = uuid.uuid4()
    patient_id = uuid.uuid4()

    async with platform_sessionmaker() as session, session.begin():
        session.add(Plan(id=plan_id, name=f"plan-3c31-{suffix}", price_cents=19900))
        await session.flush()
        session.add(
            Clinic(
                id=clinic_id,
                slug=f"c3c31-{suffix}",
                name="Clínica 3C.3.1",
                timezone=timezone_name,
                min_booking_notice_minutes=min_notice_minutes,
                booking_horizon_days=horizon_days,
                slot_step_minutes=slot_step_minutes,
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
                    full_name="Admin 3C31",
                    role=Role.CLINIC_ADMIN.value,
                    active=True,
                ),
                User(
                    id=recep_ok_id,
                    clinic_id=clinic_id,
                    email=f"recep-ok-{suffix}@clinica.dev",
                    password_hash=pw_hash,
                    full_name="Recepção WalkIn",
                    role=Role.RECEPTIONIST.value,
                    permissions={"can_create_walk_in": True},
                    active=True,
                ),
                User(
                    id=recep_no_walkin_id,
                    clinic_id=clinic_id,
                    email=f"recep-no-{suffix}@clinica.dev",
                    password_hash=pw_hash,
                    full_name="Recepção Sem WalkIn",
                    role=Role.RECEPTIONIST.value,
                    permissions={"can_create_walk_in": False},
                    active=True,
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                Professional(
                    id=prof1_id, clinic_id=clinic_id, display_name="Dra. Ana", active=True
                ),
                Professional(
                    id=prof2_id, clinic_id=clinic_id, display_name="Dr. Bruno", active=True
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                Service(
                    id=svc_id,
                    clinic_id=clinic_id,
                    name="Consulta 30",
                    duration_minutes=30,
                    buffer_minutes=5,
                    price_cents=20000,
                    active=True,
                ),
                Service(
                    id=svc_unoffered_id,
                    clinic_id=clinic_id,
                    name="Não ofertado",
                    duration_minutes=30,
                    buffer_minutes=0,
                    price_cents=10000,
                    active=True,
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                ProfessionalService(
                    clinic_id=clinic_id, professional_id=prof1_id, service_id=svc_id
                ),
                ProfessionalService(
                    clinic_id=clinic_id, professional_id=prof2_id, service_id=svc_id
                ),
                Room(id=room_id, clinic_id=clinic_id, name="Sala 1", active=True),
                Patient(
                    id=patient_id,
                    clinic_id=clinic_id,
                    full_name="Paciente Teste",
                    phone_e164="+5511999990001",
                ),
            ]
        )
        for weekday in range(5):
            for pid in (prof1_id, prof2_id):
                session.add(
                    WorkingHour(
                        clinic_id=clinic_id,
                        professional_id=pid,
                        weekday=weekday,
                        start_time=time(8, 0),
                        end_time=time(18, 0),
                    )
                )

    return {
        "clinic_id": str(clinic_id),
        "admin_email": f"admin-{suffix}@clinica.dev",
        "recep_ok_email": f"recep-ok-{suffix}@clinica.dev",
        "recep_no_email": f"recep-no-{suffix}@clinica.dev",
        "password": password,
        "prof1_id": str(prof1_id),
        "prof2_id": str(prof2_id),
        "svc_id": str(svc_id),
        "svc_unoffered_id": str(svc_unoffered_id),
        "room_id": str(room_id),
        "patient_id": str(patient_id),
    }


async def _login(client: AsyncClient, email: str, password: str) -> str:
    res = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200
    return str(res.json()["access_token"])


async def test_create_appointment_validation_walkin_cache_and_audit(
    _ensure_migrated_schema: None,
) -> None:
    seeded = await _seed_booking_clinic(timezone_name="America/New_York")
    # Monday 2027-06-07 09:00 EDT = 13:00 UTC
    now_utc = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    clock = FixedClock(now_utc)
    slot_utc = local_wall_time_to_utc(
        datetime(2027, 6, 7, tzinfo=UTC).date(),
        time(9, 0),
        "America/New_York",
    )

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: clock
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        admin_tok = await _login(client, seeded["admin_email"], seeded["password"])
        recep_no_tok = await _login(client, seeded["recep_no_email"], seeded["password"])

        # 1. clinic_id in body -> 422
        r_body_cid = await client.post(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={
                "clinic_id": seeded["clinic_id"],
                "patient_id": seeded["patient_id"],
                "professional_id": seeded["prof1_id"],
                "service_id": seeded["svc_id"],
                "starts_at": slot_utc.isoformat(),
            },
        )
        assert r_body_cid.status_code == 422

        # 2. Walk-in without can_create_walk_in -> 403
        r_walkin_denied = await client.post(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {recep_no_tok}"},
            json={
                "patient_id": seeded["patient_id"],
                "professional_id": seeded["prof1_id"],
                "service_id": seeded["svc_id"],
                "starts_at": (now_utc + timedelta(minutes=5)).isoformat(),
                "is_walk_in": True,
            },
        )
        assert r_walkin_denied.status_code == 403

        # 3. Valid creation -> 201, UTC stored, history & audit without PII, cache bumped
        redis = create_redis_client(get_settings().redis_url)
        try:
            ver_before = await redis.get(
                build_clinic_version_key(uuid.UUID(seeded["clinic_id"]))
            )
            r_created = await client.post(
                "/api/v1/appointments",
                headers={"Authorization": f"Bearer {admin_tok}"},
                json={
                    "patient_id": seeded["patient_id"],
                    "professional_id": seeded["prof1_id"],
                    "service_id": seeded["svc_id"],
                    "room_id": seeded["room_id"],
                    "starts_at": slot_utc.isoformat(),
                },
            )
            assert r_created.status_code == 201
            body = r_created.json()
            assert body["status"] == AppointmentStatus.PENDENTE.value
            assert body["clinic_id"] == seeded["clinic_id"]
            appt_id = uuid.UUID(body["id"])

            ver_after = await redis.get(
                build_clinic_version_key(uuid.UUID(seeded["clinic_id"]))
            )
            assert int(ver_after or 0) > int(ver_before or 0)
        finally:
            await redis.aclose()

        async with platform_sessionmaker() as session:
            hist = (
                await session.execute(
                    select(AppointmentStatusHistory).where(
                        AppointmentStatusHistory.appointment_id == appt_id
                    )
                )
            ).scalar_one()
            assert hist.from_status is None
            assert hist.to_status == AppointmentStatus.PENDENTE.value

            audit = (
                await session.execute(
                    select(AuditLog).where(
                        AuditLog.entity == "appointment",
                        AuditLog.entity_id == appt_id,
                        AuditLog.action == "appointment.created",
                    )
                )
            ).scalar_one()
            assert "Paciente Teste" not in str(audit.after)
            assert "+5511999990001" not in str(audit.after)


async def test_concurrent_booking_professional_and_room_exclusion_returns_201_and_409(
    _ensure_migrated_schema: None,
) -> None:
    seeded = await _seed_booking_clinic()
    now_utc = datetime(2027, 6, 7, 9, 0, tzinfo=UTC)
    clock = FixedClock(now_utc)
    slot_prof = local_wall_time_to_utc(
        datetime(2027, 6, 7, tzinfo=UTC).date(),
        time(9, 0),
        "America/Sao_Paulo",
    )
    slot_room = local_wall_time_to_utc(
        datetime(2027, 6, 7, tzinfo=UTC).date(),
        time(11, 0),
        "America/Sao_Paulo",
    )

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: clock
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        tok = await _login(client, seeded["admin_email"], seeded["password"])
        headers = {"Authorization": f"Bearer {tok}"}

        # 1. Same professional concurrent requests
        r1, r2 = await asyncio.gather(
            client.post(
                "/api/v1/appointments",
                headers=headers,
                json={
                    "patient_id": seeded["patient_id"],
                    "professional_id": seeded["prof1_id"],
                    "service_id": seeded["svc_id"],
                    "starts_at": slot_prof.isoformat(),
                },
            ),
            client.post(
                "/api/v1/appointments",
                headers=headers,
                json={
                    "patient_id": seeded["patient_id"],
                    "professional_id": seeded["prof1_id"],
                    "service_id": seeded["svc_id"],
                    "starts_at": slot_prof.isoformat(),
                },
            ),
        )
        statuses = sorted([r1.status_code, r2.status_code])
        assert statuses == [201, 409]
        conflict_resp = r1 if r1.status_code == 409 else r2
        assert conflict_resp.json()["code"] == "slot_unavailable"

        # 2. Different professionals, same room concurrent requests
        rr1, rr2 = await asyncio.gather(
            client.post(
                "/api/v1/appointments",
                headers=headers,
                json={
                    "patient_id": seeded["patient_id"],
                    "professional_id": seeded["prof1_id"],
                    "service_id": seeded["svc_id"],
                    "room_id": seeded["room_id"],
                    "starts_at": slot_room.isoformat(),
                },
            ),
            client.post(
                "/api/v1/appointments",
                headers=headers,
                json={
                    "patient_id": seeded["patient_id"],
                    "professional_id": seeded["prof2_id"],
                    "service_id": seeded["svc_id"],
                    "room_id": seeded["room_id"],
                    "starts_at": slot_room.isoformat(),
                },
            ),
        )
        assert sorted([rr1.status_code, rr2.status_code]) == [201, 409]
        room_conflict = rr1 if rr1.status_code == 409 else rr2
        assert room_conflict.json()["code"] == "slot_unavailable"


async def test_idempotency_key_replay_conflict_concurrency_and_rls(
    _ensure_migrated_schema: None,
) -> None:
    seeded = await _seed_booking_clinic()
    other_clinic = await _seed_booking_clinic()
    now_utc = datetime(2027, 6, 7, 9, 0, tzinfo=UTC)
    clock = FixedClock(now_utc)
    slot_a = local_wall_time_to_utc(
        datetime(2027, 6, 7, tzinfo=UTC).date(),
        time(14, 0),
        "America/Sao_Paulo",
    )
    slot_b = local_wall_time_to_utc(
        datetime(2027, 6, 7, tzinfo=UTC).date(),
        time(15, 0),
        "America/Sao_Paulo",
    )

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: clock
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        tok_a = await _login(client, seeded["admin_email"], seeded["password"])
        tok_b = await _login(client, other_clinic["admin_email"], other_clinic["password"])
        idem_key = f"idem-{uuid.uuid4()}"

        # Concurrent requests with same Idempotency-Key + same body -> only 1 row created
        payload = {
            "patient_id": seeded["patient_id"],
            "professional_id": seeded["prof1_id"],
            "service_id": seeded["svc_id"],
            "starts_at": slot_a.isoformat(),
        }
        c1, c2 = await asyncio.gather(
            client.post(
                "/api/v1/appointments",
                headers={"Authorization": f"Bearer {tok_a}", "Idempotency-Key": idem_key},
                json=payload,
            ),
            client.post(
                "/api/v1/appointments",
                headers={"Authorization": f"Bearer {tok_a}", "Idempotency-Key": idem_key},
                json=payload,
            ),
        )
        for resp in (c1, c2):
            assert resp.status_code in (201, 409)
            if resp.status_code == 409:
                assert resp.json()["code"] == "idempotency_in_progress"

        # Sequential replay with same key + same body -> returns exact same appointment id
        replay = await client.post(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok_a}", "Idempotency-Key": idem_key},
            json=payload,
        )
        assert replay.status_code == 201
        created_id = replay.json()["id"]

        async with platform_sessionmaker() as session:
            count_appts = await session.scalar(
                select(func.count())
                .select_from(Appointment)
                .where(
                    Appointment.clinic_id == uuid.UUID(seeded["clinic_id"]),
                    Appointment.starts_at == slot_a,
                )
            )
            assert count_appts == 1

        # Same key + different body -> 409 idempotency_conflict
        diff = await client.post(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok_a}", "Idempotency-Key": idem_key},
            json={**payload, "starts_at": slot_b.isoformat()},
        )
        assert diff.status_code == 409
        assert diff.json()["code"] == "idempotency_conflict"

        # Same key in another clinic -> succeeds independently (no cross-tenant replay)
        other_resp = await client.post(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok_b}", "Idempotency-Key": idem_key},
            json={
                "patient_id": other_clinic["patient_id"],
                "professional_id": other_clinic["prof1_id"],
                "service_id": other_clinic["svc_id"],
                "starts_at": slot_a.isoformat(),
            },
        )
        assert other_resp.status_code == 201
        assert other_resp.json()["id"] != created_id

    # RLS on idempotency_keys: app_user without app.clinic_id sees 0 rows
    async with tenant_sessionmaker() as tenant_session:
        no_guc_rows = (await tenant_session.execute(select(IdempotencyKey))).scalars().all()
        assert len(no_guc_rows) == 0
        await tenant_session.execute(
            text("SELECT set_config('app.clinic_id', :cid, false)"),
            {"cid": seeded["clinic_id"]},
        )
        clinic_a_rows = (await tenant_session.execute(select(IdempotencyKey))).scalars().all()
        assert len(clinic_a_rows) >= 1
        assert all(r.clinic_id == uuid.UUID(seeded["clinic_id"]) for r in clinic_a_rows)


async def test_suspended_clinic_rejected_on_create_appointment(
    _ensure_migrated_schema: None,
) -> None:
    seeded = await _seed_booking_clinic()
    now_utc = datetime(2027, 6, 7, 9, 0, tzinfo=UTC)
    clock = FixedClock(now_utc)
    slot = local_wall_time_to_utc(
        datetime(2027, 6, 7, tzinfo=UTC).date(),
        time(16, 0),
        "America/Sao_Paulo",
    )
    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: clock
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        tok = await _login(client, seeded["admin_email"], seeded["password"])
        async with platform_sessionmaker() as session, session.begin():
            await session.execute(
                text("UPDATE clinics SET status = 'suspensa' WHERE id = :cid"),
                {"cid": uuid.UUID(seeded["clinic_id"])},
            )
        resp = await client.post(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "patient_id": seeded["patient_id"],
                "professional_id": seeded["prof1_id"],
                "service_id": seeded["svc_id"],
                "starts_at": slot.isoformat(),
            },
        )
        assert resp.status_code == 403, resp.text
        assert resp.json()["code"] == "clinic_suspended"


async def test_create_appointment_rules_notice_horizon_unoffered_and_walkin_allowed(
    _ensure_migrated_schema: None,
) -> None:
    seeded = await _seed_booking_clinic(
        timezone_name="America/Sao_Paulo",
        min_notice_minutes=60,
        horizon_days=30,
    )
    now_utc = datetime(2027, 6, 7, 12, 0, tzinfo=UTC)  # 09:00 BRT
    clock = FixedClock(now_utc)
    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: clock
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        recep_ok = await _login(client, seeded["recep_ok_email"], seeded["password"])
        headers = {"Authorization": f"Bearer {recep_ok}"}

        # 1. Below min_booking_notice (15 min < 60 min) -> 422
        r_notice = await client.post(
            "/api/v1/appointments",
            headers=headers,
            json={
                "patient_id": seeded["patient_id"],
                "professional_id": seeded["prof1_id"],
                "service_id": seeded["svc_id"],
                "starts_at": (now_utc + timedelta(minutes=15)).isoformat(),
            },
        )
        assert r_notice.status_code == 422
        assert r_notice.json()["code"] == "min_booking_notice"

        # 2. Beyond booking_horizon_days (45d > 30d) -> 422
        r_horizon = await client.post(
            "/api/v1/appointments",
            headers=headers,
            json={
                "patient_id": seeded["patient_id"],
                "professional_id": seeded["prof1_id"],
                "service_id": seeded["svc_id"],
                "starts_at": (now_utc + timedelta(days=45)).isoformat(),
            },
        )
        assert r_horizon.status_code == 422
        assert r_horizon.json()["code"] == "booking_horizon_exceeded"

        # 3. Unoffered service -> 422
        r_unoffered = await client.post(
            "/api/v1/appointments",
            headers=headers,
            json={
                "patient_id": seeded["patient_id"],
                "professional_id": seeded["prof1_id"],
                "service_id": seeded["svc_unoffered_id"],
                "starts_at": (now_utc + timedelta(hours=3)).isoformat(),
            },
        )
        assert r_unoffered.status_code == 422
        assert r_unoffered.json()["code"] == "service_not_offered_by_professional"

        # 4. Walk-in with can_create_walk_in=True bypasses notice/grid -> 201
        r_walkin = await client.post(
            "/api/v1/appointments",
            headers=headers,
            json={
                "patient_id": seeded["patient_id"],
                "professional_id": seeded["prof1_id"],
                "service_id": seeded["svc_id"],
                "starts_at": (now_utc + timedelta(minutes=7)).isoformat(),
                "is_walk_in": True,
            },
        )
        assert r_walkin.status_code == 201
        assert r_walkin.json()["is_walk_in"] is True
