from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.api.v1.public import get_notification_port, get_turnstile_verifier
from app.config.settings import clear_settings_cache, get_settings
from app.core.appointments import local_wall_time_to_utc
from app.core.clock import FixedClock, get_booking_clock
from app.core.rbac import Role
from app.core.security import hash_password
from app.database.redis import create_redis_client
from app.database.session import dispose_engines, platform_sessionmaker
from app.integrations.notifications import FakeNotificationAdapter
from app.integrations.turnstile import FakeTurnstileVerifier
from app.main import create_app
from app.models import (
    Appointment,
    Clinic,
    Patient,
    Plan,
    Professional,
    ProfessionalService,
    Room,
    Service,
    User,
    WorkingHour,
)

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_N_CONCURRENT = 20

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
async def _pool_and_redis(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[None, None]:
    monkeypatch.setenv("DB_POOL_SIZE", "25")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "10")
    clear_settings_cache()
    await dispose_engines()

    redis_url = get_settings().REDIS_URL
    if redis_url is not None:
        redis_client = create_redis_client(redis_url.get_secret_value())
        try:
            keys = [key async for key in redis_client.scan_iter(match="rl:*")]
            keys.extend([key async for key in redis_client.scan_iter(match="avail:*")])
            keys.extend([key async for key in redis_client.scan_iter(match="otp:*")])
            if keys:
                await redis_client.delete(*keys)
        finally:
            await redis_client.aclose()
    try:
        yield
    finally:
        if redis_url is not None:
            redis_client = create_redis_client(redis_url.get_secret_value())
            try:
                keys = [key async for key in redis_client.scan_iter(match="rl:*")]
                keys.extend([key async for key in redis_client.scan_iter(match="avail:*")])
                keys.extend([key async for key in redis_client.scan_iter(match="otp:*")])
                if keys:
                    await redis_client.delete(*keys)
            finally:
                await redis_client.aclose()
        await dispose_engines()
        clear_settings_cache()


async def _seed_bundle(suffix: str) -> dict[str, object]:
    pw_hash = hash_password("ConcMatrix#2026")
    async with platform_sessionmaker() as session:
        plan = Plan(
            name=f"Plan-CM-{suffix}-{uuid.uuid4().hex[:6]}",
            max_professionals=30,
            price_cents=19900,
        )
        session.add(plan)
        await session.flush()

        slug = f"cm-{suffix}-{uuid.uuid4().hex[:6]}"
        clinic = Clinic(
            name=f"Clínica CM {suffix}",
            slug=slug,
            plan_id=plan.id,
            timezone="America/Sao_Paulo",
            slot_step_minutes=15,
            min_booking_notice_minutes=0,
            booking_horizon_days=90,
            status="ativa",
        )
        session.add(clinic)
        await session.flush()

        admin_email = f"admin-cm-{suffix}-{uuid.uuid4().hex[:6]}@example.com"
        session.add(
            User(
                clinic_id=clinic.id,
                email=admin_email,
                password_hash=pw_hash,
                role=Role.CLINIC_ADMIN.value,
                full_name="Admin CM",
                active=True,
            )
        )

        profs: list[Professional] = []
        for idx in range(2):
            p = Professional(
                clinic_id=clinic.id,
                display_name=f"Prof CM {idx}",
                public_bookable=True,
                active=True,
            )
            profs.append(p)
        session.add_all(profs)

        svc = Service(
            clinic_id=clinic.id,
            name="Consulta CM",
            duration_minutes=30,
            buffer_minutes=0,
            price_cents=15000,
            active=True,
        )
        room1 = Room(clinic_id=clinic.id, name="Sala 1", active=True)
        room2 = Room(clinic_id=clinic.id, name="Sala 2", active=True)
        patient = Patient(
            clinic_id=clinic.id,
            full_name="Paciente CM",
            phone_e164="+5511955550001",
        )
        session.add_all([svc, room1, room2, patient])
        await session.flush()

        for p in profs:
            session.add(
                ProfessionalService(
                    clinic_id=clinic.id,
                    professional_id=p.id,
                    service_id=svc.id,
                )
            )
            for wd in range(7):
                session.add(
                    WorkingHour(
                        clinic_id=clinic.id,
                        professional_id=p.id,
                        weekday=wd,
                        start_time=time(7, 0),
                        end_time=time(20, 0),
                    )
                )
        await session.commit()

        return {
            "clinic_id": clinic.id,
            "slug": slug,
            "admin_email": admin_email,
            "prof1_id": profs[0].id,
            "prof2_id": profs[1].id,
            "svc_id": svc.id,
            "room1_id": room1.id,
            "room2_id": room2.id,
            "patient_id": patient.id,
        }


async def _login(client: AsyncClient, email: str) -> str:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "ConcMatrix#2026"},
    )
    assert resp.status_code == 200, resp.text
    return str(resp.json()["access_token"])


@pytest.mark.asyncio
async def test_n20_same_professional_same_slot_exact_1_created_19_conflict(
    _ensure_migrated_schema: None,
) -> None:
    data = await _seed_bundle("same-prof")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        token = await _login(client, str(data["admin_email"]))
        resps = await asyncio.gather(
            *[
                client.post(
                    "/api/v1/appointments",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "patient_id": str(data["patient_id"]),
                        "professional_id": str(data["prof1_id"]),
                        "service_id": str(data["svc_id"]),
                        "room_id": str(data["room1_id"]),
                        "payment_type": "particular",
                        "starts_at": slot.isoformat(),
                    },
                )
                for _ in range(_N_CONCURRENT)
            ]
        )
    codes = [r.status_code for r in resps]
    assert codes.count(201) == 1, codes
    assert codes.count(409) == _N_CONCURRENT - 1, codes
    assert all(c < 500 for c in codes)

    async with platform_sessionmaker() as session:
        cnt = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(Appointment)
                    .where(Appointment.clinic_id == data["clinic_id"])
                )
            ).scalar_one()
        )
        assert cnt == 1


@pytest.mark.asyncio
async def test_n20_partially_overlapping_same_professional_exact_1_created(
    _ensure_migrated_schema: None,
) -> None:
    data = await _seed_bundle("overlap")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    base = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        token = await _login(client, str(data["admin_email"]))
        resps = await asyncio.gather(
            *[
                client.post(
                    "/api/v1/appointments",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "patient_id": str(data["patient_id"]),
                        "professional_id": str(data["prof1_id"]),
                        "service_id": str(data["svc_id"]),
                        "payment_type": "particular",
                        "starts_at": (
                            base + timedelta(minutes=15 if i % 2 == 1 else 0)
                        ).isoformat(),
                    },
                )
                for i in range(_N_CONCURRENT)
            ]
        )
    codes = [r.status_code for r in resps]
    assert codes.count(201) == 1, codes
    assert codes.count(409) == _N_CONCURRENT - 1, codes
    assert all(c < 500 for c in codes)


@pytest.mark.asyncio
async def test_n20_different_professionals_same_room_exact_1_created(
    _ensure_migrated_schema: None,
) -> None:
    data = await _seed_bundle("same-room")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        token = await _login(client, str(data["admin_email"]))
        resps = await asyncio.gather(
            *[
                client.post(
                    "/api/v1/appointments",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "patient_id": str(data["patient_id"]),
                        "professional_id": str(
                            data["prof1_id"] if i % 2 == 0 else data["prof2_id"]
                        ),
                        "service_id": str(data["svc_id"]),
                        "room_id": str(data["room1_id"]),
                        "payment_type": "particular",
                        "starts_at": slot.isoformat(),
                    },
                )
                for i in range(_N_CONCURRENT)
            ]
        )
    codes = [r.status_code for r in resps]
    assert codes.count(201) == 1, codes
    assert codes.count(409) == _N_CONCURRENT - 1, codes
    assert all(c < 500 for c in codes)


@pytest.mark.asyncio
async def test_n20_same_professional_different_rooms_exact_1_created(
    _ensure_migrated_schema: None,
) -> None:
    data = await _seed_bundle("diff-rooms")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        token = await _login(client, str(data["admin_email"]))
        resps = await asyncio.gather(
            *[
                client.post(
                    "/api/v1/appointments",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "patient_id": str(data["patient_id"]),
                        "professional_id": str(data["prof1_id"]),
                        "service_id": str(data["svc_id"]),
                        "room_id": str(
                            data["room1_id"] if i % 2 == 0 else data["room2_id"]
                        ),
                        "payment_type": "particular",
                        "starts_at": slot.isoformat(),
                    },
                )
                for i in range(_N_CONCURRENT)
            ]
        )
    codes = [r.status_code for r in resps]
    assert codes.count(201) == 1, codes
    assert codes.count(409) == _N_CONCURRENT - 1, codes
    assert all(c < 500 for c in codes)


@pytest.mark.asyncio
async def test_n20_distinct_non_overlapping_slots_all_20_succeed(
    _ensure_migrated_schema: None,
) -> None:
    data = await _seed_bundle("distinct")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    base = local_wall_time_to_utc(date(2027, 6, 7), time(8, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        token = await _login(client, str(data["admin_email"]))
        resps = await asyncio.gather(
            *[
                client.post(
                    "/api/v1/appointments",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "patient_id": str(data["patient_id"]),
                        "professional_id": str(
                            data["prof1_id"] if i < 10 else data["prof2_id"]
                        ),
                        "service_id": str(data["svc_id"]),
                        "payment_type": "particular",
                        "starts_at": (base + timedelta(minutes=30 * (i % 10))).isoformat(),
                    },
                )
                for i in range(_N_CONCURRENT)
            ]
        )
    codes = [r.status_code for r in resps]
    assert codes.count(201) == _N_CONCURRENT, codes


@pytest.mark.asyncio
async def test_n20_mixed_staff_and_public_portal_exact_1_created(
    _ensure_migrated_schema: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = await _seed_bundle("mixed")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")
    monkeypatch.setattr("app.services.public_portal._PUBLIC_BOOKING_IP_RATE_LIMIT_MAX", 50)
    monkeypatch.setattr("app.services.public_portal._OTP_IP_RATE_LIMIT_MAX", 50)

    fake_notif = FakeNotificationAdapter()
    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    app.dependency_overrides[get_notification_port] = lambda: fake_notif
    app.dependency_overrides[get_turnstile_verifier] = lambda: FakeTurnstileVerifier()

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        token = await _login(client, str(data["admin_email"]))
        portal_otps: list[tuple[str, str]] = []
        for i in range(10):
            phone = f"+551194444{i:04d}"
            r_otp = await client.post(
                f"/api/v1/public/clinics/{data['slug']}/otp",
                json={"phone_e164": phone, "turnstile_token": "valid"},
            )
            assert r_otp.status_code == 202
            portal_otps.append((phone, fake_notif.sent_otps[-1]["code"]))

        staff_tasks = [
            client.post(
                "/api/v1/appointments",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "patient_id": str(data["patient_id"]),
                    "professional_id": str(data["prof1_id"]),
                    "service_id": str(data["svc_id"]),
                    "payment_type": "particular",
                    "starts_at": slot.isoformat(),
                },
            )
            for _ in range(10)
        ]
        portal_tasks = [
            client.post(
                f"/api/v1/public/clinics/{data['slug']}/appointments",
                json={
                    "professional_id": str(data["prof1_id"]),
                    "service_id": str(data["svc_id"]),
                    "starts_at": slot.isoformat(),
                    "full_name": f"Portal {i}",
                    "phone_e164": phone,
                    "otp_code": code,
                    "consent_booking": True,
                },
            )
            for i, (phone, code) in enumerate(portal_otps)
        ]
        resps = await asyncio.gather(*staff_tasks, *portal_tasks)

    codes = [r.status_code for r in resps]
    assert codes.count(201) == 1, codes
    assert codes.count(409) == 19, codes
    assert all(c < 500 for c in codes)


@pytest.mark.asyncio
async def test_n20_concurrent_reschedules_to_same_target_exact_1_success(
    _ensure_migrated_schema: None,
) -> None:
    data = await _seed_bundle("resched")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    base = local_wall_time_to_utc(date(2027, 6, 7), time(8, 0), "America/Sao_Paulo")
    target = local_wall_time_to_utc(date(2027, 6, 8), time(15, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        token = await _login(client, str(data["admin_email"]))
        appt_ids: list[str] = []
        for i in range(_N_CONCURRENT):
            resp = await client.post(
                "/api/v1/appointments",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "patient_id": str(data["patient_id"]),
                    "professional_id": str(data["prof1_id"]),
                    "service_id": str(data["svc_id"]),
                    "payment_type": "particular",
                    "starts_at": (base + timedelta(minutes=30 * i)).isoformat(),
                },
            )
            assert resp.status_code == 201, resp.text
            appt_ids.append(str(resp.json()["id"]))

        resps = await asyncio.gather(
            *[
                client.post(
                    f"/api/v1/appointments/{aid}/reschedule",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"starts_at": target.isoformat()},
                )
                for aid in appt_ids
            ]
        )

    codes = [r.status_code for r in resps]
    assert codes.count(200) == 1, codes
    assert codes.count(409) == _N_CONCURRENT - 1, codes
    assert all(c < 500 for c in codes)
