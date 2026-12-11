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
from sqlalchemy import select, text

from app.config.settings import get_settings
from app.core.appointments import local_wall_time_to_utc
from app.core.clock import FixedClock, get_booking_clock
from app.core.rbac import Role
from app.core.security import hash_password
from app.database.redis import create_redis_client
from app.database.session import dispose_engines, platform_sessionmaker
from app.main import create_app
from app.models import (
    AppointmentStatusHistory,
    AuditLog,
    Clinic,
    Patient,
    Plan,
    Professional,
    ProfessionalService,
    Room,
    ScheduleBlock,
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
async def _cleanup_redis_keys() -> AsyncGenerator[None, None]:
    redis_url = get_settings().REDIS_URL
    if redis_url is not None:
        redis_client = create_redis_client(redis_url.get_secret_value())
        try:
            keys = [key async for key in redis_client.scan_iter(match="rl:auth:*")]
            keys.extend([key async for key in redis_client.scan_iter(match="avail:*")])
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
                keys = [key async for key in redis_client.scan_iter(match="rl:auth:*")]
                keys.extend([key async for key in redis_client.scan_iter(match="avail:*")])
                if keys:
                    await redis_client.delete(*keys)
            finally:
                await redis_client.aclose()


async def _seed_clinic_bundle(suffix: str) -> dict[str, uuid.UUID | str]:
    pw_hash = hash_password("RescheduleTest#2026")
    async with platform_sessionmaker() as session:
        plan = (
            await session.execute(select(Plan).where(Plan.name == f"Plan-{suffix}"))
        ).scalar_one_or_none()
        if plan is None:
            plan = Plan(
                name=f"Plan-{suffix}",
                max_professionals=10,
                price_cents=19900,
            )
            session.add(plan)
            await session.flush()

        clinic = Clinic(
            name=f"Clínica Reagendamento {suffix}",
            slug=f"clinica-reag-{suffix}-{uuid.uuid4().hex[:6]}",
            plan_id=plan.id,
            timezone="America/Sao_Paulo",
            slot_step_minutes=15,
            min_booking_notice_minutes=60,
            booking_horizon_days=60,
            status="ativa",
        )
        session.add(clinic)
        await session.flush()

        admin_email = f"admin-r-{suffix}-{uuid.uuid4().hex[:6]}@example.com"
        rec_email = f"rec-r-{suffix}-{uuid.uuid4().hex[:6]}@example.com"
        prof_email = f"prof-r-{suffix}-{uuid.uuid4().hex[:6]}@example.com"
        admin = User(
            clinic_id=clinic.id,
            email=admin_email,
            password_hash=pw_hash,
            role=Role.CLINIC_ADMIN.value,
            full_name="Admin Clínica",
            active=True,
        )
        rec = User(
            clinic_id=clinic.id,
            email=rec_email,
            password_hash=pw_hash,
            role=Role.RECEPTIONIST.value,
            full_name="Recepção",
            active=True,
        )
        prof_user = User(
            clinic_id=clinic.id,
            email=prof_email,
            password_hash=pw_hash,
            role=Role.PROFESSIONAL.value,
            full_name="Dra. Camila",
            active=True,
        )
        session.add_all([admin, rec, prof_user])
        await session.flush()

        prof1 = Professional(
            clinic_id=clinic.id,
            user_id=prof_user.id,
            display_name="Dra. Camila",
            active=True,
        )
        prof2 = Professional(
            clinic_id=clinic.id,
            display_name="Dr. Henrique",
            active=True,
        )
        session.add_all([prof1, prof2])
        await session.flush()

        service = Service(
            clinic_id=clinic.id,
            name="Consulta Geral",
            duration_minutes=30,
            buffer_minutes=0,
            price_cents=20000,
            active=True,
        )
        room1 = Room(clinic_id=clinic.id, name="Sala 1", active=True)
        room2 = Room(clinic_id=clinic.id, name="Sala 2", active=True)
        session.add_all([service, room1, room2])
        await session.flush()

        session.add_all(
            [
                ProfessionalService(
                    clinic_id=clinic.id,
                    professional_id=prof1.id,
                    service_id=service.id,
                ),
                ProfessionalService(
                    clinic_id=clinic.id,
                    professional_id=prof2.id,
                    service_id=service.id,
                ),
                WorkingHour(
                    clinic_id=clinic.id,
                    professional_id=prof1.id,
                    weekday=0,
                    start_time=time(8, 0),
                    end_time=time(18, 0),
                ),
                WorkingHour(
                    clinic_id=clinic.id,
                    professional_id=prof2.id,
                    weekday=0,
                    start_time=time(8, 0),
                    end_time=time(18, 0),
                ),
            ]
        )

        patient = Patient(
            clinic_id=clinic.id,
            full_name="Paciente Teste",
            phone_e164="+5511999990001",
            email="paciente.teste@example.com",
        )
        session.add(patient)
        await session.commit()

        return {
            "clinic_id": clinic.id,
            "prof1_id": prof1.id,
            "prof2_id": prof2.id,
            "service_id": service.id,
            "room1_id": room1.id,
            "room2_id": room2.id,
            "patient_id": patient.id,
            "admin_email": admin_email,
            "rec_email": rec_email,
            "prof_email": prof_email,
        }


async def _login(client: AsyncClient, email: str) -> str:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "RescheduleTest#2026"},
    )
    assert resp.status_code == 200, resp.text
    return str(resp.json()["access_token"])


async def _create_appt(
    client: AsyncClient,
    token: str,
    *,
    prof_id: uuid.UUID,
    service_id: uuid.UUID,
    patient_id: uuid.UUID,
    starts_at: datetime,
    room_id: uuid.UUID | None = None,
) -> dict[str, object]:
    body: dict[str, object] = {
        "patient_id": str(patient_id),
        "professional_id": str(prof_id),
        "service_id": str(service_id),
        "payment_type": "particular",
        "starts_at": starts_at.isoformat(),
        "is_walk_in": False,
    }
    if room_id is not None:
        body["room_id"] = str(room_id)
    resp = await client.post(
        "/api/v1/appointments",
        headers={"Authorization": f"Bearer {token}"},
        json=body,
    )
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


@pytest.mark.asyncio
async def test_reschedule_happy_path_updates_slot_history_audit_and_cache(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    data = await _seed_clinic_bundle("happy")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    old_start = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")
    new_start = local_wall_time_to_utc(date(2027, 6, 7), time(11, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            rec_token = await _login(client, str(data["rec_email"]))
            created = await _create_appt(
                client,
                rec_token,
                prof_id=uuid.UUID(str(data["prof1_id"])),
                service_id=uuid.UUID(str(data["service_id"])),
                patient_id=uuid.UUID(str(data["patient_id"])),
                starts_at=old_start,
                room_id=uuid.UUID(str(data["room1_id"])),
            )
            appt_id = str(created["id"])

            redis_url = get_settings().REDIS_URL
            assert redis_url is not None
            redis_client = create_redis_client(redis_url.get_secret_value())
            try:
                version_key = build_professional_version_key(
                    uuid.UUID(str(data["clinic_id"])),
                    uuid.UUID(str(data["prof1_id"])),
                )
                before_ver = int(await redis_client.get(version_key) or 0)
            finally:
                await redis_client.aclose()

            resp = await client.post(
                f"/api/v1/appointments/{appt_id}/reschedule",
                headers={"Authorization": f"Bearer {rec_token}"},
                json={
                    "starts_at": new_start.isoformat(),
                    "room_id": str(data["room2_id"]),
                    "reason": "Pedido do paciente",
                },
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["reschedule_count"] == 1
            assert body["room_id"] == str(data["room2_id"])
            assert datetime.fromisoformat(body["starts_at"]) == new_start

            # Old slot (09:00) is now free for another appointment
            second = await _create_appt(
                client,
                rec_token,
                prof_id=uuid.UUID(str(data["prof1_id"])),
                service_id=uuid.UUID(str(data["service_id"])),
                patient_id=uuid.UUID(str(data["patient_id"])),
                starts_at=old_start,
                room_id=uuid.UUID(str(data["room1_id"])),
            )
            assert second["id"] != appt_id

            redis_url = get_settings().REDIS_URL
            assert redis_url is not None
            redis_client = create_redis_client(redis_url.get_secret_value())
            try:
                after_ver = int(await redis_client.get(version_key) or 0)
                assert after_ver > before_ver
            finally:
                await redis_client.aclose()

        async with platform_sessionmaker() as session:
            hist_rows = (
                await session.execute(
                    select(AppointmentStatusHistory)
                    .where(AppointmentStatusHistory.appointment_id == uuid.UUID(appt_id))
                    .order_by(AppointmentStatusHistory.changed_at.asc())
                )
            ).scalars().all()
            assert len(hist_rows) == 2
            assert hist_rows[-1].reason == "Pedido do paciente"

            audit_rows = (
                await session.execute(
                    select(AuditLog).where(
                        AuditLog.entity_id == uuid.UUID(appt_id),
                        AuditLog.action == "appointment.rescheduled",
                    )
                )
            ).scalars().all()
            assert len(audit_rows) == 1
            assert "Paciente Teste" not in str(audit_rows[0].after)
    finally:
        await dispose_engines()


@pytest.mark.asyncio
async def test_reschedule_to_overlapping_own_slot_succeeds(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    data = await _seed_clinic_bundle("self-overlap")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    old_start = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")
    shifted_start = local_wall_time_to_utc(date(2027, 6, 7), time(9, 15), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            admin_token = await _login(client, str(data["admin_email"]))
            created = await _create_appt(
                client,
                admin_token,
                prof_id=uuid.UUID(str(data["prof1_id"])),
                service_id=uuid.UUID(str(data["service_id"])),
                patient_id=uuid.UUID(str(data["patient_id"])),
                starts_at=old_start,
            )
            resp = await client.post(
                f"/api/v1/appointments/{created['id']}/reschedule",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"starts_at": shifted_start.isoformat()},
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["reschedule_count"] == 1
    finally:
        await dispose_engines()


@pytest.mark.asyncio
async def test_reschedule_rejects_terminal_past_notice_horizon_hours_and_block(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    data = await _seed_clinic_bundle("rules")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    old_start = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")
    block_start = local_wall_time_to_utc(date(2027, 6, 7), time(14, 0), "America/Sao_Paulo")
    block_end = local_wall_time_to_utc(date(2027, 6, 7), time(15, 0), "America/Sao_Paulo")

    async with platform_sessionmaker() as session:
        session.add(
            ScheduleBlock(
                clinic_id=uuid.UUID(str(data["clinic_id"])),
                professional_id=uuid.UUID(str(data["prof1_id"])),
                starts_at=block_start,
                ends_at=block_end,
                reason="Almoço",
            )
        )
        await session.commit()

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            admin_token = await _login(client, str(data["admin_email"]))
            appt = await _create_appt(
                client,
                admin_token,
                prof_id=uuid.UUID(str(data["prof1_id"])),
                service_id=uuid.UUID(str(data["service_id"])),
                patient_id=uuid.UUID(str(data["patient_id"])),
                starts_at=old_start,
            )
            appt_id = str(appt["id"])

            # Past
            past_resp = await client.post(
                f"/api/v1/appointments/{appt_id}/reschedule",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"starts_at": datetime(2027, 6, 7, 9, 0, tzinfo=UTC).isoformat()},
            )
            assert past_resp.status_code == 422

            # Insufficient notice (< 60 min from 10:00 UTC)
            short_notice = await client.post(
                f"/api/v1/appointments/{appt_id}/reschedule",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"starts_at": datetime(2027, 6, 7, 10, 30, tzinfo=UTC).isoformat()},
            )
            assert short_notice.status_code == 422

            # Beyond 60-day horizon
            far_future = local_wall_time_to_utc(
                date(2027, 9, 6), time(9, 0), "America/Sao_Paulo"
            )
            horizon_resp = await client.post(
                f"/api/v1/appointments/{appt_id}/reschedule",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"starts_at": far_future.isoformat()},
            )
            assert horizon_resp.status_code == 422

            # Outside working hours (19:00 local)
            off_hours = local_wall_time_to_utc(
                date(2027, 6, 7), time(19, 0), "America/Sao_Paulo"
            )
            off_resp = await client.post(
                f"/api/v1/appointments/{appt_id}/reschedule",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"starts_at": off_hours.isoformat()},
            )
            assert off_resp.status_code == 422

            # Schedule block conflict
            block_resp = await client.post(
                f"/api/v1/appointments/{appt_id}/reschedule",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"starts_at": block_start.isoformat()},
            )
            assert block_resp.status_code == 409
            assert block_resp.json()["code"] == "slot_unavailable"

            # Terminal state (cancelado)
            cancel_resp = await client.post(
                f"/api/v1/appointments/{appt_id}/cancel",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"reason": "Cancelado pelo teste"},
            )
            assert cancel_resp.status_code == 200
            term_resp = await client.post(
                f"/api/v1/appointments/{appt_id}/reschedule",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={
                    "starts_at": local_wall_time_to_utc(
                        date(2027, 6, 7), time(16, 0), "America/Sao_Paulo"
                    ).isoformat()
                },
            )
            assert term_resp.status_code == 422
            assert term_resp.json()["code"] == "invalid_status_transition"
    finally:
        await dispose_engines()


@pytest.mark.asyncio
async def test_reschedule_conflict_room_exclusion_and_concurrency(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    data = await _seed_clinic_bundle("conc")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot_a = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")
    slot_b = local_wall_time_to_utc(date(2027, 6, 7), time(10, 0), "America/Sao_Paulo")
    target_slot = local_wall_time_to_utc(date(2027, 6, 7), time(15, 0), "America/Sao_Paulo")
    room_busy = local_wall_time_to_utc(date(2027, 6, 7), time(13, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            admin_token = await _login(client, str(data["admin_email"]))
            appt1 = await _create_appt(
                client,
                admin_token,
                prof_id=uuid.UUID(str(data["prof1_id"])),
                service_id=uuid.UUID(str(data["service_id"])),
                patient_id=uuid.UUID(str(data["patient_id"])),
                starts_at=slot_a,
                room_id=uuid.UUID(str(data["room1_id"])),
            )
            appt2 = await _create_appt(
                client,
                admin_token,
                prof_id=uuid.UUID(str(data["prof1_id"])),
                service_id=uuid.UUID(str(data["service_id"])),
                patient_id=uuid.UUID(str(data["patient_id"])),
                starts_at=slot_b,
                room_id=uuid.UUID(str(data["room2_id"])),
            )
            # prof2 occupies room1 at 13:00
            await _create_appt(
                client,
                admin_token,
                prof_id=uuid.UUID(str(data["prof2_id"])),
                service_id=uuid.UUID(str(data["service_id"])),
                patient_id=uuid.UUID(str(data["patient_id"])),
                starts_at=room_busy,
                room_id=uuid.UUID(str(data["room1_id"])),
            )

            # Room conflict via PostgreSQL EXCLUDE constraint 23P01
            room_conflict = await client.post(
                f"/api/v1/appointments/{appt1['id']}/reschedule",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={
                    "starts_at": room_busy.isoformat(),
                    "room_id": str(data["room1_id"]),
                },
            )
            assert room_conflict.status_code == 409
            assert room_conflict.json()["code"] == "slot_unavailable"

            # Concurrent reschedules to the exact same target slot
            r1, r2 = await asyncio.gather(
                client.post(
                    f"/api/v1/appointments/{appt1['id']}/reschedule",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json={"starts_at": target_slot.isoformat()},
                ),
                client.post(
                    f"/api/v1/appointments/{appt2['id']}/reschedule",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json={"starts_at": target_slot.isoformat()},
                ),
            )
            statuses = sorted([r1.status_code, r2.status_code])
            assert statuses == [200, 409], f"Unexpected statuses: {statuses} {r1.text} {r2.text}"
    finally:
        await dispose_engines()


@pytest.mark.asyncio
async def test_reschedule_rbac_cross_tenant_and_suspended_clinic(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    data_a = await _seed_clinic_bundle("tenant-a")
    data_b = await _seed_clinic_bundle("tenant-b")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")
    next_slot = local_wall_time_to_utc(date(2027, 6, 7), time(11, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            admin_a = await _login(client, str(data_a["admin_email"]))
            prof_a = await _login(client, str(data_a["prof_email"]))
            admin_b = await _login(client, str(data_b["admin_email"]))

            appt_a = await _create_appt(
                client,
                admin_a,
                prof_id=uuid.UUID(str(data_a["prof1_id"])),
                service_id=uuid.UUID(str(data_a["service_id"])),
                patient_id=uuid.UUID(str(data_a["patient_id"])),
                starts_at=slot,
            )

            # Professional cannot reschedule -> 403
            prof_resp = await client.post(
                f"/api/v1/appointments/{appt_a['id']}/reschedule",
                headers={"Authorization": f"Bearer {prof_a}"},
                json={"starts_at": next_slot.isoformat()},
            )
            assert prof_resp.status_code == 403

            # Extra clinic_id in payload -> 422
            extra_resp = await client.post(
                f"/api/v1/appointments/{appt_a['id']}/reschedule",
                headers={"Authorization": f"Bearer {admin_a}"},
                json={
                    "starts_at": next_slot.isoformat(),
                    "clinic_id": str(data_b["clinic_id"]),
                },
            )
            assert extra_resp.status_code == 422

            # Room of another clinic -> 404
            other_room = await client.post(
                f"/api/v1/appointments/{appt_a['id']}/reschedule",
                headers={"Authorization": f"Bearer {admin_a}"},
                json={
                    "starts_at": next_slot.isoformat(),
                    "room_id": str(data_b["room1_id"]),
                },
            )
            assert other_room.status_code == 404

            # Appointment of another clinic -> 404
            cross_appt = await client.post(
                f"/api/v1/appointments/{appt_a['id']}/reschedule",
                headers={"Authorization": f"Bearer {admin_b}"},
                json={"starts_at": next_slot.isoformat()},
            )
            assert cross_appt.status_code == 404

            # Suspended clinic with pre-suspension token -> 403
            async with platform_sessionmaker() as session:
                await session.execute(
                    text("UPDATE clinics SET status = 'suspensa' WHERE id = :cid"),
                    {"cid": uuid.UUID(str(data_a["clinic_id"]))},
                )
                await session.commit()

            susp_resp = await client.post(
                f"/api/v1/appointments/{appt_a['id']}/reschedule",
                headers={"Authorization": f"Bearer {admin_a}"},
                json={"starts_at": next_slot.isoformat()},
            )
            assert susp_resp.status_code == 403
            assert susp_resp.json()["code"] == "clinic_suspended"
    finally:
        await dispose_engines()
