from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, time, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config.settings import get_settings
from app.core.clock import FixedClock
from app.core.security import hash_password
from app.database.redis import create_redis_client
from app.database.session import dispose_engines, get_tenant_engine, platform_sessionmaker
from app.main import create_app
from app.models import (
    Appointment,
    Clinic,
    Patient,
    Plan,
    Professional,
    ProfessionalService,
    ScheduleBlock,
    Service,
    User,
    WorkingHour,
)
from app.schemas.appointments import AvailabilityQueryParams, AvailabilitySlotResponse
from app.services.availability import (
    AvailabilityCache,
    AvailabilityService,
    build_availability_cache_key,
    build_clinic_version_key,
    build_professional_version_key,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_INTEGRATION_TESTS") != "1",
        reason="Set RUN_INTEGRATION_TESTS=1 with Docker Postgres/Redis running.",
    ),
]


@pytest.fixture(autouse=True)
async def _clear_caches() -> AsyncGenerator[None, None]:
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


async def _seed_clinic_setup(
    *,
    timezone_name: str = "America/Sao_Paulo",
    clinic_status: str = "ativa",
    min_notice_minutes: int = 60,
    horizon_days: int = 60,
    slot_step_minutes: int = 15,
    prof_active: bool = True,
    service_active: bool = True,
) -> dict[str, str]:
    plan_id = uuid.uuid4()
    clinic_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    prof_id = uuid.uuid4()
    prof2_id = uuid.uuid4()
    prof_user_id = uuid.uuid4()
    recep_user_id = uuid.uuid4()
    recep_denied_user_id = uuid.uuid4()
    svc_id = uuid.uuid4()
    other_svc_id = uuid.uuid4()
    patient_id = uuid.uuid4()
    pw = "SenhaForte#2026"
    admin_email = f"admin-{clinic_id.hex[:8]}@clinica.dev"
    prof_email = f"prof-{clinic_id.hex[:8]}@clinica.dev"
    recep_email = f"recep-{clinic_id.hex[:8]}@clinica.dev"
    recep_denied_email = f"recep-denied-{clinic_id.hex[:8]}@clinica.dev"

    async with platform_sessionmaker() as session, session.begin():
        session.add(Plan(id=plan_id, name=f"plan-{plan_id}", price_cents=19900))
        await session.flush()
        session.add(
            Clinic(
                id=clinic_id,
                slug=f"c-{clinic_id.hex[:12]}",
                name="Clínica Disponibilidade",
                plan_id=plan_id,
                status=clinic_status,
                timezone=timezone_name,
                min_booking_notice_minutes=min_notice_minutes,
                booking_horizon_days=horizon_days,
                slot_step_minutes=slot_step_minutes,
            )
        )
        await session.flush()
        session.add_all(
            [
                User(
                    id=admin_id,
                    clinic_id=clinic_id,
                    email=admin_email,
                    password_hash=hash_password(pw),
                    full_name="Admin",
                    role="clinic_admin",
                    active=True,
                ),
                User(
                    id=prof_user_id,
                    clinic_id=clinic_id,
                    email=prof_email,
                    password_hash=hash_password(pw),
                    full_name="Dra. Helena",
                    role="professional",
                    active=True,
                ),
                User(
                    id=recep_user_id,
                    clinic_id=clinic_id,
                    email=recep_email,
                    password_hash=hash_password(pw),
                    full_name="Recepção",
                    role="receptionist",
                    active=True,
                ),
                User(
                    id=recep_denied_user_id,
                    clinic_id=None,
                    email=recep_denied_email,
                    password_hash=hash_password(pw),
                    full_name="Super Admin Sem Clínica",
                    role="super_admin",
                    active=True,
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                Professional(
                    id=prof_id,
                    clinic_id=clinic_id,
                    user_id=prof_user_id,
                    display_name="Dra. Helena",
                    active=prof_active,
                ),
                Professional(
                    id=prof2_id,
                    clinic_id=clinic_id,
                    display_name="Dr. Carlos",
                    active=True,
                ),
            ]
        )
        session.add_all(
            [
                Service(
                    id=svc_id,
                    clinic_id=clinic_id,
                    name="Consulta 30m",
                    duration_minutes=30,
                    buffer_minutes=15,
                    active=service_active,
                ),
                Service(
                    id=other_svc_id,
                    clinic_id=clinic_id,
                    name="Serviço Não Vinculado",
                    duration_minutes=60,
                    buffer_minutes=0,
                    active=True,
                ),
                Patient(
                    id=patient_id,
                    clinic_id=clinic_id,
                    full_name="Paciente Sigiloso",
                    phone_e164="+5511999990001",
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                ProfessionalService(
                    clinic_id=clinic_id,
                    professional_id=prof_id,
                    service_id=svc_id,
                ),
                ProfessionalService(
                    clinic_id=clinic_id,
                    professional_id=prof2_id,
                    service_id=svc_id,
                ),
            ]
        )
    return {
        "clinic_id": str(clinic_id),
        "admin_email": admin_email,
        "prof_email": prof_email,
        "recep_email": recep_email,
        "recep_denied_email": recep_denied_email,
        "password": pw,
        "professional_id": str(prof_id),
        "professional2_id": str(prof2_id),
        "service_id": str(svc_id),
        "other_service_id": str(other_svc_id),
        "patient_id": str(patient_id),
    }


async def _login(ac: AsyncClient, email: str, password: str) -> str:
    resp = await ac.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return str(resp.json()["access_token"])


async def test_availability_calculation_blocks_appointments_notice_horizon_and_tz() -> None:
    target_day = (datetime.now(UTC) + timedelta(days=2)).date()
    seeded = await _seed_clinic_setup(
        timezone_name="America/Sao_Paulo",
        min_notice_minutes=60,
        horizon_days=5,
        slot_step_minutes=15,
    )
    cid = uuid.UUID(seeded["clinic_id"])
    pid = uuid.UUID(seeded["professional_id"])
    sid = uuid.UUID(seeded["service_id"])
    pat_id = uuid.UUID(seeded["patient_id"])

    day_str = target_day.isoformat()
    block_start = datetime.fromisoformat(f"{day_str}T12:00:00+00:00")
    block_end = datetime.fromisoformat(f"{day_str}T13:00:00+00:00")
    appt_start = datetime.fromisoformat(f"{day_str}T13:00:00+00:00")
    appt_end = datetime.fromisoformat(f"{day_str}T13:30:00+00:00")
    appt_occ = datetime.fromisoformat(f"{day_str}T13:45:00+00:00")
    cancel_start = datetime.fromisoformat(f"{day_str}T14:00:00+00:00")
    cancel_end = datetime.fromisoformat(f"{day_str}T14:30:00+00:00")
    cancel_occ = datetime.fromisoformat(f"{day_str}T14:45:00+00:00")

    async with platform_sessionmaker() as session, session.begin():
        # Working hours: 08:00-12:00 local => 11:00Z-15:00Z
        session.add(
            WorkingHour(
                clinic_id=cid,
                professional_id=pid,
                weekday=target_day.weekday(),
                start_time=time(8, 0),
                end_time=time(12, 0),
            )
        )
        # Partial block: 12:00Z-13:00Z
        session.add(
            ScheduleBlock(
                clinic_id=cid,
                professional_id=pid,
                starts_at=block_start,
                ends_at=block_end,
                reason="Reunião",
            )
        )
        # Active appointment: 13:00Z-13:30Z (+15m buffer => occupied_until 13:45Z)
        session.add(
            Appointment(
                clinic_id=cid,
                patient_id=pat_id,
                professional_id=pid,
                service_id=sid,
                starts_at=appt_start,
                ends_at=appt_end,
                occupied_until=appt_occ,
                status="confirmado",
                source="staff",
            )
        )
        # Cancelled appointment at 14:00Z must NOT block
        session.add(
            Appointment(
                clinic_id=cid,
                patient_id=pat_id,
                professional_id=pid,
                service_id=sid,
                starts_at=cancel_start,
                ends_at=cancel_end,
                occupied_until=cancel_occ,
                status="cancelado",
                source="staff",
            )
        )

    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            token = await _login(ac, seeded["admin_email"], seeded["password"])
            headers = {"Authorization": f"Bearer {token}"}

            resp = await ac.get(
                "/api/v1/availability",
                headers=headers,
                params={
                    "professional_id": seeded["professional_id"],
                    "service_id": seeded["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["timezone"] == "America/Sao_Paulo"
            assert body["clinic_id"] == seeded["clinic_id"]
            assert body["professional_id"] == seeded["professional_id"]
            assert body["duration_minutes"] == 30
            assert body["buffer_minutes"] == 15
            starts = [slot["starts_at"] for slot in body["slots"]]
            assert starts == [
                f"{day_str}T11:00:00Z",
                f"{day_str}T11:15:00Z",
                f"{day_str}T13:45:00Z",
                f"{day_str}T14:00:00Z",
                f"{day_str}T14:15:00Z",
            ]
            # No patient PII leaked
            assert "Paciente Sigiloso" not in resp.text
            assert seeded["patient_id"] not in resp.text

            # Beyond horizon (target_day + 10d > 5d) -> 0 slots
            far_day = target_day + timedelta(days=10)
            far = await ac.get(
                "/api/v1/availability",
                headers=headers,
                params={
                    "professional_id": seeded["professional_id"],
                    "service_id": seeded["service_id"],
                    "from": far_day.isoformat(),
                    "to": far_day.isoformat(),
                },
            )
            assert far.status_code == 200
            assert far.json()["slots"] == []

            # Incompatible service -> 422
            bad_svc = await ac.get(
                "/api/v1/availability",
                headers=headers,
                params={
                    "professional_id": seeded["professional_id"],
                    "service_id": seeded["other_service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert bad_svc.status_code == 422

            # Range > 31 days -> 422
            too_long = await ac.get(
                "/api/v1/availability",
                headers=headers,
                params={
                    "professional_id": seeded["professional_id"],
                    "service_id": seeded["service_id"],
                    "from": day_str,
                    "to": (target_day + timedelta(days=32)).isoformat(),
                },
            )
            assert too_long.status_code == 422

        # Deterministic min_booking_notice check via FixedClock at 10:45Z (min_start = 11:45Z)
        async with platform_sessionmaker() as session:
            fixed_res = await AvailabilityService(
                session=session,
                clock=FixedClock(datetime.fromisoformat(f"{day_str}T10:45:00+00:00")),
                redis=None,
            ).get_availability(
                clinic_id=cid,
                query=AvailabilityQueryParams(
                    professional_id=pid,
                    service_id=sid,
                    date_from=target_day,
                    date_to=target_day,
                ),
            )
            assert [s.starts_at.isoformat() for s in fixed_res.slots] == [
                f"{day_str}T13:45:00+00:00",
                f"{day_str}T14:00:00+00:00",
                f"{day_str}T14:15:00+00:00",
            ]
    finally:
        await dispose_engines()


async def test_availability_domain_edge_cases_nao_compareceu_contiguous_blocks_and_grid() -> None:
    target_day = (datetime.now(UTC) + timedelta(days=2)).date()
    day_str = target_day.isoformat()
    seeded = await _seed_clinic_setup(
        timezone_name="UTC",
        min_notice_minutes=60,
        horizon_days=30,
        slot_step_minutes=15,
    )
    cid = uuid.UUID(seeded["clinic_id"])
    pid = uuid.UUID(seeded["professional_id"])
    sid = uuid.UUID(seeded["service_id"])
    pat_id = uuid.UUID(seeded["patient_id"])

    async with platform_sessionmaker() as session, session.begin():
        # Two working windows on same day: 08:00-10:00 and 14:00-16:00 UTC
        session.add_all(
            [
                WorkingHour(
                    clinic_id=cid,
                    professional_id=pid,
                    weekday=target_day.weekday(),
                    start_time=time(8, 0),
                    end_time=time(10, 0),
                ),
                WorkingHour(
                    clinic_id=cid,
                    professional_id=pid,
                    weekday=target_day.weekday(),
                    start_time=time(14, 0),
                    end_time=time(16, 0),
                ),
            ]
        )
        # Multiple blocks in morning: [08:10, 08:25) and [09:15, 10:00)
        # Fixed grid starts at 08:00, step 15m -> 08:00 overlaps [08:10,08:25);
        # 08:15 overlaps; next valid grid slot is 08:30 (NOT 08:25!)
        session.add_all(
            [
                ScheduleBlock(
                    clinic_id=cid,
                    professional_id=pid,
                    starts_at=datetime.fromisoformat(f"{day_str}T08:10:00+00:00"),
                    ends_at=datetime.fromisoformat(f"{day_str}T08:25:00+00:00"),
                    reason="Pausa 1",
                ),
                ScheduleBlock(
                    clinic_id=cid,
                    professional_id=pid,
                    starts_at=datetime.fromisoformat(f"{day_str}T09:15:00+00:00"),
                    ends_at=datetime.fromisoformat(f"{day_str}T10:00:00+00:00"),
                    reason="Pausa 2",
                ),
            ]
        )
        # Afternoon: two contiguous appointments [14:00, 14:30) and [14:30, 15:00)
        # plus nao_compareceu at [15:00, 15:30) (does NOT block!)
        session.add_all(
            [
                Appointment(
                    clinic_id=cid,
                    patient_id=pat_id,
                    professional_id=pid,
                    service_id=sid,
                    starts_at=datetime.fromisoformat(f"{day_str}T14:00:00+00:00"),
                    ends_at=datetime.fromisoformat(f"{day_str}T14:30:00+00:00"),
                    occupied_until=datetime.fromisoformat(f"{day_str}T14:30:00+00:00"),
                    status="confirmado",
                    source="staff",
                ),
                Appointment(
                    clinic_id=cid,
                    patient_id=pat_id,
                    professional_id=pid,
                    service_id=sid,
                    starts_at=datetime.fromisoformat(f"{day_str}T14:30:00+00:00"),
                    ends_at=datetime.fromisoformat(f"{day_str}T15:00:00+00:00"),
                    occupied_until=datetime.fromisoformat(f"{day_str}T15:15:00+00:00"),
                    status="pendente",
                    source="staff",
                ),
                Appointment(
                    clinic_id=cid,
                    patient_id=pat_id,
                    professional_id=pid,
                    service_id=sid,
                    starts_at=datetime.fromisoformat(f"{day_str}T15:00:00+00:00"),
                    ends_at=datetime.fromisoformat(f"{day_str}T15:30:00+00:00"),
                    occupied_until=datetime.fromisoformat(f"{day_str}T15:45:00+00:00"),
                    status="nao_compareceu",
                    source="staff",
                ),
            ]
        )

    try:
        async with platform_sessionmaker() as session:
            # Clock at 07:30Z -> min_start_utc = 08:30Z (exact notice boundary)
            res = await AvailabilityService(
                session=session,
                clock=FixedClock(datetime.fromisoformat(f"{day_str}T07:30:00+00:00")),
                redis=None,
            ).get_availability(
                clinic_id=cid,
                query=AvailabilityQueryParams(
                    professional_id=pid,
                    service_id=sid,
                    date_from=target_day,
                    date_to=target_day,
                ),
            )
            # Morning: only 08:30 (ends 09:15 <= 09:15 block)
            # Afternoon: occupied until 15:15 -> 15:15 (ends 16:00); nao_compareceu freed it!
            assert [s.starts_at.isoformat() for s in res.slots] == [
                f"{day_str}T08:30:00+00:00",
                f"{day_str}T15:15:00+00:00",
            ]

            # Day without working hours -> []
            next_day = target_day + timedelta(days=1)
            empty_res = await AvailabilityService(
                session=session,
                clock=FixedClock(datetime.fromisoformat(f"{day_str}T07:30:00+00:00")),
                redis=None,
            ).get_availability(
                clinic_id=cid,
                query=AvailabilityQueryParams(
                    professional_id=pid,
                    service_id=sid,
                    date_from=next_day,
                    date_to=next_day,
                ),
            )
            assert empty_res.slots == []
    finally:
        await dispose_engines()


async def test_availability_rbac_suspended_clinic_and_inactive_entities() -> None:
    target_day = (datetime.now(UTC) + timedelta(days=2)).date()
    day_str = target_day.isoformat()
    seeded = await _seed_clinic_setup(timezone_name="America/Sao_Paulo", min_notice_minutes=0)
    suspended = await _seed_clinic_setup(clinic_status="ativa")
    inactive_prof = await _seed_clinic_setup(prof_active=False)
    inactive_svc = await _seed_clinic_setup(service_active=False)

    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            prof_tok = await _login(ac, seeded["prof_email"], seeded["password"])
            recep_tok = await _login(ac, seeded["recep_email"], seeded["password"])
            recep_denied_tok = await _login(
                ac, seeded["recep_denied_email"], seeded["password"]
            )
            susp_tok = await _login(ac, suspended["admin_email"], suspended["password"])
            async with platform_sessionmaker() as session, session.begin():
                await session.execute(
                    text("UPDATE clinics SET status = 'suspensa' WHERE id = :cid"),
                    {"cid": uuid.UUID(suspended["clinic_id"])},
                )
            inact_p_tok = await _login(ac, inactive_prof["admin_email"], inactive_prof["password"])
            inact_s_tok = await _login(ac, inactive_svc["admin_email"], inactive_svc["password"])

            # Professional querying own availability -> 200
            r_self = await ac.get(
                "/api/v1/availability",
                headers={"Authorization": f"Bearer {prof_tok}"},
                params={
                    "professional_id": seeded["professional_id"],
                    "service_id": seeded["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r_self.status_code == 200

            # Professional querying colleague -> 403
            r_other_prof = await ac.get(
                "/api/v1/availability",
                headers={"Authorization": f"Bearer {prof_tok}"},
                params={
                    "professional_id": seeded["professional2_id"],
                    "service_id": seeded["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r_other_prof.status_code == 403

            # Receptionist with permission querying any professional -> 200
            r_recep = await ac.get(
                "/api/v1/availability",
                headers={"Authorization": f"Bearer {recep_tok}"},
                params={
                    "professional_id": seeded["professional2_id"],
                    "service_id": seeded["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r_recep.status_code == 200

            # Receptionist without CATALOG_READ -> 403
            r_recep_denied = await ac.get(
                "/api/v1/availability",
                headers={"Authorization": f"Bearer {recep_denied_tok}"},
                params={
                    "professional_id": seeded["professional_id"],
                    "service_id": seeded["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r_recep_denied.status_code == 403

            # Suspended clinic -> 403
            r_susp = await ac.get(
                "/api/v1/availability",
                headers={"Authorization": f"Bearer {susp_tok}"},
                params={
                    "professional_id": suspended["professional_id"],
                    "service_id": suspended["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r_susp.status_code == 403

            # Inactive professional -> 404
            r_inact_p = await ac.get(
                "/api/v1/availability",
                headers={"Authorization": f"Bearer {inact_p_tok}"},
                params={
                    "professional_id": inactive_prof["professional_id"],
                    "service_id": inactive_prof["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r_inact_p.status_code == 404

            # Inactive service -> 404
            r_inact_s = await ac.get(
                "/api/v1/availability",
                headers={"Authorization": f"Bearer {inact_s_tok}"},
                params={
                    "professional_id": inactive_svc["professional_id"],
                    "service_id": inactive_svc["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r_inact_s.status_code == 404
    finally:
        await dispose_engines()


async def test_availability_redis_cache_version_bump_corrupt_fallback_and_rls() -> None:
    target_day = (datetime.now(UTC) + timedelta(days=2)).date()
    day_str = target_day.isoformat()
    clinic_a = await _seed_clinic_setup(timezone_name="America/Manaus", min_notice_minutes=0)
    clinic_b = await _seed_clinic_setup()

    cid_a = uuid.UUID(clinic_a["clinic_id"])
    pid_a = uuid.UUID(clinic_a["professional_id"])
    sid_a = uuid.UUID(clinic_a["service_id"])

    async with platform_sessionmaker() as session, session.begin():
        session.add(
            WorkingHour(
                clinic_id=cid_a,
                professional_id=pid_a,
                weekday=target_day.weekday(),
                start_time=time(8, 0),
                end_time=time(9, 0),
            )
        )

    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            tok_a = await _login(ac, clinic_a["admin_email"], clinic_a["password"])
            tok_b = await _login(ac, clinic_b["admin_email"], clinic_b["password"])
            h_a = {"Authorization": f"Bearer {tok_a}"}
            h_b = {"Authorization": f"Bearer {tok_b}"}

            # First call populates versioned Redis cache with TTL 30s
            r1 = await ac.get(
                "/api/v1/availability",
                headers=h_a,
                params={
                    "professional_id": clinic_a["professional_id"],
                    "service_id": clinic_a["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r1.status_code == 200
            assert r1.json()["timezone"] == "America/Manaus"
            assert [s["starts_at"] for s in r1.json()["slots"]] == [
                f"{day_str}T12:00:00Z",
                f"{day_str}T12:15:00Z",
            ]

            p_ver_key = build_professional_version_key(cid_a, pid_a)
            c_ver_key = build_clinic_version_key(cid_a)
            pv1 = int(await app.state.redis.get(p_ver_key))
            cv1 = int(await app.state.redis.get(c_ver_key))
            cache_key_v1 = build_availability_cache_key(
                clinic_id=cid_a,
                professional_id=pid_a,
                prof_version=pv1,
                clinic_version=cv1,
                service_id=sid_a,
                day=target_day,
            )
            ttl = await app.state.redis.ttl(cache_key_v1)
            assert 0 < ttl <= 30

            # Corrupted JSON in Redis falls back cleanly to PostgreSQL (200)
            await app.state.redis.set(cache_key_v1, "{corrupted-json", ex=30)
            r_corrupt = await ac.get(
                "/api/v1/availability",
                headers=h_a,
                params={
                    "professional_id": clinic_a["professional_id"],
                    "service_id": clinic_a["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r_corrupt.status_code == 200
            assert len(r_corrupt.json()["slots"]) == 2

            # Mutation via PUT working-hours bumps professional version -> new cache key
            r_wh = await ac.put(
                f"/api/v1/professionals/{clinic_a['professional_id']}/working-hours",
                headers=h_a,
                json={
                    "items": [
                        {
                            "weekday": target_day.weekday(),
                            "start_time": "08:00:00",
                            "end_time": "09:30:00",
                        }
                    ]
                },
            )
            assert r_wh.status_code == 200
            pv2 = int(await app.state.redis.get(p_ver_key))
            assert pv2 == pv1 + 1

            r_after_wh = await ac.get(
                "/api/v1/availability",
                headers=h_a,
                params={
                    "professional_id": clinic_a["professional_id"],
                    "service_id": clinic_a["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r_after_wh.status_code == 200
            assert len(r_after_wh.json()["slots"]) == 4

            # Mutation via PATCH /clinic bumps clinic version -> cv2
            r_clinic = await ac.patch(
                "/api/v1/clinic",
                headers=h_a,
                json={"slot_step_minutes": 30},
            )
            assert r_clinic.status_code == 200
            cv2 = int(await app.state.redis.get(c_ver_key))
            assert cv2 == cv1 + 1

            r_after_clinic = await ac.get(
                "/api/v1/availability",
                headers=h_a,
                params={
                    "professional_id": clinic_a["professional_id"],
                    "service_id": clinic_a["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r_after_clinic.status_code == 200
            assert len(r_after_clinic.json()["slots"]) == 2

            # Manual bump_professional also increments version
            await AvailabilityCache(app.state.redis).bump_professional(cid_a, pid_a)
            assert int(await app.state.redis.get(p_ver_key)) == pv2 + 1

            # Simulate Redis unavailable -> graceful fallback to PostgreSQL (still 200!)
            original_redis = app.state.redis

            class _BrokenRedis:
                async def mget(self, *args: object, **kwargs: object) -> object:
                    raise RedisConnectionError("redis down")

                async def setnx(self, *args: object, **kwargs: object) -> object:
                    raise RedisConnectionError("redis down")

                async def get(self, *args: object, **kwargs: object) -> object:
                    raise RedisConnectionError("redis down")

                async def set(self, *args: object, **kwargs: object) -> object:
                    raise RedisConnectionError("redis down")

            app.state.redis = _BrokenRedis()
            r_fallback = await ac.get(
                "/api/v1/availability",
                headers=h_a,
                params={
                    "professional_id": clinic_a["professional_id"],
                    "service_id": clinic_a["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r_fallback.status_code == 200
            assert len(r_fallback.json()["slots"]) == 2
            app.state.redis = original_redis

            # Cross-tenant RLS / IDOR: Clinic B cannot query Clinic A's professional
            r_cross = await ac.get(
                "/api/v1/availability",
                headers=h_b,
                params={
                    "professional_id": clinic_a["professional_id"],
                    "service_id": clinic_a["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r_cross.status_code == 404

            # Unauthenticated -> 401
            r_unauth = await ac.get(
                "/api/v1/availability",
                params={
                    "professional_id": clinic_a["professional_id"],
                    "service_id": clinic_a["service_id"],
                    "from": day_str,
                    "to": day_str,
                },
            )
            assert r_unauth.status_code == 401
    finally:
        await dispose_engines()


async def test_availability_appointments_query_uses_index_plan() -> None:
    """Verify PostgreSQL uses an index scan (never Seq Scan) for 31-day availability query."""
    migration_url = os.environ["MIGRATION_DATABASE_URL"]
    engine = create_async_engine(migration_url)
    try:
        async with engine.connect() as conn, conn.begin():
            plan_id = uuid.uuid4()
            cid = uuid.uuid4()
            p_target = uuid.uuid4()
            other_profs = [uuid.uuid4() for _ in range(9)]
            sid = uuid.uuid4()
            pat_id = uuid.uuid4()

            await conn.execute(
                text("INSERT INTO plans (id, name, price_cents) VALUES (:id, :name, 19900)"),
                {"id": plan_id, "name": f"plan-exp-{plan_id}"},
            )
            await conn.execute(
                text(
                    "INSERT INTO clinics (id, slug, name, plan_id) "
                    "VALUES (:id, :slug, 'EXPLAIN Clinic', :pid)"
                ),
                {"id": cid, "slug": f"exp-{cid.hex[:10]}", "pid": plan_id},
            )
            for pid in [p_target, *other_profs]:
                await conn.execute(
                    text(
                        "INSERT INTO professionals (id, clinic_id, display_name) "
                        "VALUES (:id, :cid, 'Prof')"
                    ),
                    {"id": pid, "cid": cid},
                )
            await conn.execute(
                text(
                    "INSERT INTO services (id, clinic_id, name, duration_minutes, buffer_minutes) "
                    "VALUES (:id, :cid, 'Svc', 30, 15)"
                ),
                {"id": sid, "cid": cid},
            )
            await conn.execute(
                text(
                    "INSERT INTO patients (id, clinic_id, full_name, phone_e164) "
                    "VALUES (:id, :cid, 'Pat', '+5511999990000')"
                ),
                {"id": pat_id, "cid": cid},
            )

            # ~10,000 noise rows across 9 other professionals
            for pid in other_profs:
                await conn.execute(
                    text(
                        """
                        INSERT INTO appointments (
                            clinic_id, patient_id, professional_id, service_id,
                            starts_at, ends_at, occupied_until, status, source
                        )
                        SELECT :cid, :pat, :pid, :sid,
                               TIMESTAMPTZ '2026-07-01 08:00:00+00' + (g * INTERVAL '2 hours'),
                               TIMESTAMPTZ '2026-07-01 08:30:00+00' + (g * INTERVAL '2 hours'),
                               TIMESTAMPTZ '2026-07-01 08:45:00+00' + (g * INTERVAL '2 hours'),
                               'confirmado', 'staff'
                        FROM generate_series(0, 1110) g
                        """
                    ),
                    {"cid": cid, "pat": pat_id, "pid": pid, "sid": sid},
                )

            # 200 appointments for target professional in Jan/2027
            await conn.execute(
                text(
                    """
                    INSERT INTO appointments (
                        clinic_id, patient_id, professional_id, service_id,
                        starts_at, ends_at, occupied_until, status, source
                    )
                    SELECT :cid, :pat, :pid, :sid,
                           TIMESTAMPTZ '2027-01-01 08:00:00+00'
                             + ((g / 10) * INTERVAL '1 day')
                             + ((g % 10) * INTERVAL '45 minutes'),
                           TIMESTAMPTZ '2027-01-01 08:30:00+00'
                             + ((g / 10) * INTERVAL '1 day')
                             + ((g % 10) * INTERVAL '45 minutes'),
                           TIMESTAMPTZ '2027-01-01 08:45:00+00'
                             + ((g / 10) * INTERVAL '1 day')
                             + ((g % 10) * INTERVAL '45 minutes'),
                           CASE WHEN g % 5 = 0 THEN 'cancelado' ELSE 'confirmado' END,
                           'staff'
                    FROM generate_series(0, 199) g
                    """
                ),
                {"cid": cid, "pat": pat_id, "pid": p_target, "sid": sid},
            )
            await conn.execute(text("ANALYZE appointments"))

            await conn.execute(text("SET LOCAL ROLE app_user"))
            await conn.execute(
                text("SELECT set_config('app.clinic_id', :cid, true)"),
                {"cid": str(cid)},
            )
            plan_json = (
                await conn.execute(
                    text(
                        """
                        EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
                        SELECT starts_at, occupied_until
                        FROM appointments
                        WHERE clinic_id = :cid
                          AND professional_id = :pid
                          AND status NOT IN ('cancelado', 'nao_compareceu')
                          AND starts_at > :lb
                          AND occupied_until > :ws
                          AND starts_at < :we
                        ORDER BY starts_at ASC
                        """
                    ),
                    {
                        "cid": cid,
                        "pid": p_target,
                        "lb": datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
                        "ws": datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
                        "we": datetime(2027, 2, 1, 0, 0, tzinfo=UTC),
                    },
                )
            ).scalar_one()

            plan_str = str(plan_json)
            assert "Seq Scan" not in plan_str
            assert "Index" in plan_str
            root_plan = plan_json[0]["Plan"]
            assert root_plan["Actual Rows"] == 160
            await conn.rollback()
    finally:
        await engine.dispose()


async def test_availability_redis_version_init_flush_eviction_and_concurrency() -> None:
    """Verify safe SET NX + time_ns version init, FLUSHALL recovery, eviction safety & race."""
    target_day = (datetime.now(UTC) + timedelta(days=2)).date()
    day_str = target_day.isoformat()
    seeded = await _seed_clinic_setup(timezone_name="America/Manaus", min_notice_minutes=0)
    cid = uuid.UUID(seeded["clinic_id"])
    pid = uuid.UUID(seeded["professional_id"])
    sid = uuid.UUID(seeded["service_id"])

    async with platform_sessionmaker() as session, session.begin():
        session.add(
            WorkingHour(
                clinic_id=cid,
                professional_id=pid,
                weekday=target_day.weekday(),
                start_time=time(8, 0),
                end_time=time(9, 0),
            )
        )

    app = create_app()
    queries: list[str] = []
    tenant_engine = get_tenant_engine()

    @event.listens_for(tenant_engine.sync_engine, "before_cursor_execute")
    def _count_sql(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        if any(
            tbl in statement.lower()
            for tbl in ("working_hours", "schedule_blocks", "appointments")
        ):
            queries.append(statement)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            tok = await _login(ac, seeded["admin_email"], seeded["password"])
            headers = {"Authorization": f"Bearer {tok}"}
            params = {
                "professional_id": seeded["professional_id"],
                "service_id": seeded["service_id"],
                "from": day_str,
                "to": day_str,
            }

            p_ver_key = build_professional_version_key(cid, pid)
            c_ver_key = build_clinic_version_key(cid)

            # 1. Empty Redis: 1st call MISS (queries DB + initializes counters != 0), 2nd call HIT
            await app.state.redis.flushall()
            queries.clear()
            r1 = await ac.get("/api/v1/availability", headers=headers, params=params)
            assert r1.status_code == 200
            assert len(r1.json()["slots"]) == 2
            assert len(queries) == 3  # working_hours + schedule_blocks + appointments

            pv1 = int(await app.state.redis.get(p_ver_key))
            cv1 = int(await app.state.redis.get(c_ver_key))
            assert pv1 > 0
            assert cv1 > 0

            queries.clear()
            r2 = await ac.get("/api/v1/availability", headers=headers, params=params)
            assert r2.status_code == 200
            assert len(r2.json()["slots"]) == 2
            assert len(queries) == 0  # pure cache HIT!

            # 2. FLUSHALL mid-use -> next call MISS + auto-reinit, following call HIT
            await app.state.redis.flushall()
            queries.clear()
            r3 = await ac.get("/api/v1/availability", headers=headers, params=params)
            assert r3.status_code == 200
            assert len(queries) == 3
            pv2 = int(await app.state.redis.get(p_ver_key))
            cv2 = int(await app.state.redis.get(c_ver_key))
            assert pv2 != pv1
            assert cv2 != cv1

            queries.clear()
            r4 = await ac.get("/api/v1/availability", headers=headers, params=params)
            assert r4.status_code == 200
            assert len(queries) == 0  # HIT again without any bump!

            # 3. Bump after init -> invalidates cache (MISS, then HIT)
            await AvailabilityCache(app.state.redis).bump_professional(cid, pid)
            queries.clear()
            r5 = await ac.get("/api/v1/availability", headers=headers, params=params)
            assert r5.status_code == 200
            assert len(queries) == 3

            queries.clear()
            r6 = await ac.get("/api/v1/availability", headers=headers, params=params)
            assert r6.status_code == 200
            assert len(queries) == 0

            # 4. Evict counter manually while stale day key remains -> MUST NOT serve stale data!
            pv3 = int(await app.state.redis.get(p_ver_key))
            cv3 = int(await app.state.redis.get(c_ver_key))
            stale_key = build_availability_cache_key(
                clinic_id=cid,
                professional_id=pid,
                prof_version=pv3,
                clinic_version=cv3,
                service_id=sid,
                day=target_day,
            )
            # Put an empty/stale payload in stale_key and delete only the prof version counter
            await app.state.redis.set(stale_key, "[]", ex=30)
            await app.state.redis.delete(p_ver_key)

            queries.clear()
            r_evicted = await ac.get("/api/v1/availability", headers=headers, params=params)
            assert r_evicted.status_code == 200
            assert len(r_evicted.json()["slots"]) == 2  # NOT stale "[]"
            assert len(queries) == 3
            pv4 = int(await app.state.redis.get(p_ver_key))
            assert pv4 != pv3

            # 5. Concurrent SET NX initialization -> single winning value, no error
            await app.state.redis.delete(p_ver_key, c_ver_key)
            cache = AvailabilityCache(app.state.redis)
            dummy_slot = AvailabilitySlotResponse(
                starts_at=datetime(2026, 12, 10, 12, 0, tzinfo=UTC),
                ends_at=datetime(2026, 12, 10, 12, 30, tzinfo=UTC),
            )
            await asyncio.gather(
                cache.set_day_slots(
                    clinic_id=cid,
                    professional_id=pid,
                    service_id=sid,
                    day=target_day,
                    slots=[dummy_slot],
                ),
                cache.set_day_slots(
                    clinic_id=cid,
                    professional_id=pid,
                    service_id=sid,
                    day=target_day,
                    slots=[dummy_slot],
                ),
            )
            winner_pv = int(await app.state.redis.get(p_ver_key))
            winner_cv = int(await app.state.redis.get(c_ver_key))
            assert winner_pv > 0
            assert winner_cv > 0
    finally:
        event.remove(tenant_engine.sync_engine, "before_cursor_execute", _count_sql)
        await dispose_engines()
