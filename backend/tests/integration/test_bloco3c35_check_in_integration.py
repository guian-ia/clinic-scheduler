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
from app.repositories.bookings import BookingRepository
from app.services.audit import AuditService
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
    pw_hash = hash_password("CheckInTest#2026")
    async with platform_sessionmaker() as session:
        plan = (
            await session.execute(select(Plan).where(Plan.name == f"Plan-ci-{suffix}"))
        ).scalar_one_or_none()
        if plan is None:
            plan = Plan(
                name=f"Plan-ci-{suffix}",
                max_professionals=10,
                price_cents=19900,
            )
            session.add(plan)
            await session.flush()

        clinic = Clinic(
            name=f"Clínica CheckIn {suffix}",
            slug=f"clinica-ci-{suffix}-{uuid.uuid4().hex[:6]}",
            plan_id=plan.id,
            timezone="America/Sao_Paulo",
            slot_step_minutes=15,
            min_booking_notice_minutes=0,
            booking_horizon_days=90,
            status="ativa",
        )
        session.add(clinic)
        await session.flush()

        admin_email = f"admin-ci-{suffix}-{uuid.uuid4().hex[:6]}@example.com"
        rec_email = f"rec-ci-{suffix}-{uuid.uuid4().hex[:6]}@example.com"
        prof_email = f"prof-ci-{suffix}-{uuid.uuid4().hex[:6]}@example.com"
        admin = User(
            clinic_id=clinic.id,
            email=admin_email,
            password_hash=pw_hash,
            role=Role.CLINIC_ADMIN.value,
            full_name="Admin CheckIn",
            active=True,
        )
        rec = User(
            clinic_id=clinic.id,
            email=rec_email,
            password_hash=pw_hash,
            role=Role.RECEPTIONIST.value,
            full_name="Recepção CheckIn",
            active=True,
        )
        prof_user = User(
            clinic_id=clinic.id,
            email=prof_email,
            password_hash=pw_hash,
            role=Role.PROFESSIONAL.value,
            full_name="Dr. CheckIn",
            active=True,
        )
        session.add_all([admin, rec, prof_user])
        await session.flush()

        prof = Professional(
            clinic_id=clinic.id,
            user_id=prof_user.id,
            display_name="Dr. CheckIn",
            active=True,
        )
        session.add(prof)
        await session.flush()

        service = Service(
            clinic_id=clinic.id,
            name="Consulta CheckIn",
            duration_minutes=30,
            buffer_minutes=0,
            price_cents=15000,
            active=True,
        )
        session.add(service)
        await session.flush()

        session.add(
            ProfessionalService(
                clinic_id=clinic.id,
                professional_id=prof.id,
                service_id=service.id,
            )
        )
        for weekday in range(7):
            session.add(
                WorkingHour(
                    clinic_id=clinic.id,
                    professional_id=prof.id,
                    weekday=weekday,
                    start_time=time(8, 0),
                    end_time=time(18, 0),
                )
            )

        patient = Patient(
            clinic_id=clinic.id,
            full_name="Paciente CheckIn Sigiloso",
            phone_e164="+5511988887777",
            email="sigiloso.checkin@example.com",
        )
        session.add(patient)
        await session.commit()

        return {
            "clinic_id": clinic.id,
            "prof_id": prof.id,
            "service_id": service.id,
            "patient_id": patient.id,
            "admin_email": admin_email,
            "rec_email": rec_email,
            "prof_email": prof_email,
        }


async def _login(client: AsyncClient, email: str) -> str:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "CheckInTest#2026"},
    )
    assert resp.status_code == 200, resp.text
    return str(resp.json()["access_token"])


async def _create_confirmed_appt(
    client: AsyncClient,
    token: str,
    *,
    prof_id: uuid.UUID,
    service_id: uuid.UUID,
    patient_id: uuid.UUID,
    starts_at: datetime,
) -> str:
    create_resp = await client.post(
        "/api/v1/appointments",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "patient_id": str(patient_id),
            "professional_id": str(prof_id),
            "service_id": str(service_id),
            "payment_type": "particular",
            "starts_at": starts_at.isoformat(),
            "is_walk_in": False,
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    appt_id = str(create_resp.json()["id"])

    confirm_resp = await client.post(
        f"/api/v1/appointments/{appt_id}/status",
        headers={"Authorization": f"Bearer {token}"},
        json={"to_status": AppointmentStatus.CONFIRMADO.value},
    )
    assert confirm_resp.status_code == 200, confirm_resp.text
    return appt_id


@pytest.mark.asyncio
async def test_check_in_happy_path_for_admin_and_receptionist_no_cache_bump(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    data = await _seed_clinic_bundle("happy")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot1 = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")
    slot2 = local_wall_time_to_utc(date(2027, 6, 7), time(10, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        admin_token = await _login(client, str(data["admin_email"]))
        rec_token = await _login(client, str(data["rec_email"]))

        appt1_id = await _create_confirmed_appt(
            client,
            admin_token,
            prof_id=uuid.UUID(str(data["prof_id"])),
            service_id=uuid.UUID(str(data["service_id"])),
            patient_id=uuid.UUID(str(data["patient_id"])),
            starts_at=slot1,
        )
        appt2_id = await _create_confirmed_appt(
            client,
            admin_token,
            prof_id=uuid.UUID(str(data["prof_id"])),
            service_id=uuid.UUID(str(data["service_id"])),
            patient_id=uuid.UUID(str(data["patient_id"])),
            starts_at=slot2,
        )

        redis_url = get_settings().REDIS_URL
        assert redis_url is not None
        version_key = build_professional_version_key(
            uuid.UUID(str(data["clinic_id"])),
            uuid.UUID(str(data["prof_id"])),
        )
        redis_client = create_redis_client(redis_url.get_secret_value())
        try:
            before_ver = int(await redis_client.get(version_key) or 0)
        finally:
            await redis_client.aclose()

        r_admin = await client.post(
            f"/api/v1/appointments/{appt1_id}/check-in",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert r_admin.status_code == 200, r_admin.text
        assert r_admin.json()["status"] == AppointmentStatus.AGUARDANDO_ATENDIMENTO.value

        r_rec = await client.post(
            f"/api/v1/appointments/{appt2_id}/check-in",
            headers={"Authorization": f"Bearer {rec_token}"},
        )
        assert r_rec.status_code == 200, r_rec.text
        assert r_rec.json()["status"] == AppointmentStatus.AGUARDANDO_ATENDIMENTO.value

        redis_client = create_redis_client(redis_url.get_secret_value())
        try:
            after_ver = int(await redis_client.get(version_key) or 0)
            assert after_ver == before_ver
        finally:
            await redis_client.aclose()

    async with platform_sessionmaker() as session:
        hist_rows = (
            await session.execute(
                select(AppointmentStatusHistory)
                .where(AppointmentStatusHistory.appointment_id == uuid.UUID(appt2_id))
                .order_by(
                    AppointmentStatusHistory.changed_at.asc(),
                    AppointmentStatusHistory.id.asc(),
                )
            )
        ).scalars().all()
        assert len(hist_rows) == 3
        check_in_hist = [
            h
            for h in hist_rows
            if h.to_status == AppointmentStatus.AGUARDANDO_ATENDIMENTO.value
        ]
        assert len(check_in_hist) == 1
        assert check_in_hist[0].from_status == AppointmentStatus.CONFIRMADO.value

        audit_rows = (
            await session.execute(
                select(AuditLog)
                .where(
                    AuditLog.entity_id == uuid.UUID(appt2_id),
                    AuditLog.action == "appointment.status_changed",
                )
                .order_by(AuditLog.id.asc())
            )
        ).scalars().all()
        assert len(audit_rows) == 2
        assert audit_rows[-1].after == {
            "status": AppointmentStatus.AGUARDANDO_ATENDIMENTO.value,
            "has_reason": False,
        }
        assert "Paciente CheckIn Sigiloso" not in str(audit_rows[-1].after)


@pytest.mark.asyncio
async def test_check_in_negative_cases_rbac_tenant_suspended_and_invalid_statuses(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    data_a = await _seed_clinic_bundle("neg-a")
    data_b = await _seed_clinic_bundle("neg-b")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot_base = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")
    slot_pend = local_wall_time_to_utc(date(2027, 6, 7), time(10, 0), "America/Sao_Paulo")
    slot_canc = local_wall_time_to_utc(date(2027, 6, 7), time(11, 0), "America/Sao_Paulo")
    slot_conc = local_wall_time_to_utc(date(2027, 6, 7), time(12, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        admin_a = await _login(client, str(data_a["admin_email"]))
        prof_a = await _login(client, str(data_a["prof_email"]))
        admin_b = await _login(client, str(data_b["admin_email"]))

        confirmed_id = await _create_confirmed_appt(
            client,
            admin_a,
            prof_id=uuid.UUID(str(data_a["prof_id"])),
            service_id=uuid.UUID(str(data_a["service_id"])),
            patient_id=uuid.UUID(str(data_a["patient_id"])),
            starts_at=slot_base,
        )

        # Professional -> 403
        r_prof = await client.post(
            f"/api/v1/appointments/{confirmed_id}/check-in",
            headers={"Authorization": f"Bearer {prof_a}"},
        )
        assert r_prof.status_code == 403

        # Nonexistent -> 404
        r_missing = await client.post(
            f"/api/v1/appointments/{uuid.uuid4()}/check-in",
            headers={"Authorization": f"Bearer {admin_a}"},
        )
        assert r_missing.status_code == 404

        # Cross-tenant -> 404
        r_cross = await client.post(
            f"/api/v1/appointments/{confirmed_id}/check-in",
            headers={"Authorization": f"Bearer {admin_b}"},
        )
        assert r_cross.status_code == 404

        # Pending -> 422
        pend_resp = await client.post(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {admin_a}"},
            json={
                "patient_id": str(data_a["patient_id"]),
                "professional_id": str(data_a["prof_id"]),
                "service_id": str(data_a["service_id"]),
                "payment_type": "particular",
                "starts_at": slot_pend.isoformat(),
                "is_walk_in": False,
            },
        )
        assert pend_resp.status_code == 201
        pend_id = str(pend_resp.json()["id"])
        r_pend = await client.post(
            f"/api/v1/appointments/{pend_id}/check-in",
            headers={"Authorization": f"Bearer {admin_a}"},
        )
        assert r_pend.status_code == 422
        assert r_pend.json()["code"] == "invalid_status_transition"

        # Cancelled -> 422
        canc_id = await _create_confirmed_appt(
            client,
            admin_a,
            prof_id=uuid.UUID(str(data_a["prof_id"])),
            service_id=uuid.UUID(str(data_a["service_id"])),
            patient_id=uuid.UUID(str(data_a["patient_id"])),
            starts_at=slot_canc,
        )
        await client.post(
            f"/api/v1/appointments/{canc_id}/cancel",
            headers={"Authorization": f"Bearer {admin_a}"},
            json={"reason": "Desistência do paciente"},
        )
        r_canc = await client.post(
            f"/api/v1/appointments/{canc_id}/check-in",
            headers={"Authorization": f"Bearer {admin_a}"},
        )
        assert r_canc.status_code == 422
        assert r_canc.json()["code"] == "invalid_status_transition"

        # Concluido -> 422
        conc_id = await _create_confirmed_appt(
            client,
            admin_a,
            prof_id=uuid.UUID(str(data_a["prof_id"])),
            service_id=uuid.UUID(str(data_a["service_id"])),
            patient_id=uuid.UUID(str(data_a["patient_id"])),
            starts_at=slot_conc,
        )
        await client.post(
            f"/api/v1/appointments/{conc_id}/check-in",
            headers={"Authorization": f"Bearer {admin_a}"},
        )
        # Double check-in (aguardando_atendimento -> aguardando_atendimento) -> 422
        r_dup = await client.post(
            f"/api/v1/appointments/{conc_id}/check-in",
            headers={"Authorization": f"Bearer {admin_a}"},
        )
        assert r_dup.status_code == 422
        assert r_dup.json()["code"] == "invalid_status_transition"

        await client.post(
            f"/api/v1/appointments/{conc_id}/status",
            headers={"Authorization": f"Bearer {admin_a}"},
            json={"to_status": AppointmentStatus.EM_ATENDIMENTO.value},
        )
        await client.post(
            f"/api/v1/appointments/{conc_id}/status",
            headers={"Authorization": f"Bearer {admin_a}"},
            json={"to_status": AppointmentStatus.CONCLUIDO.value},
        )
        r_conc = await client.post(
            f"/api/v1/appointments/{conc_id}/check-in",
            headers={"Authorization": f"Bearer {admin_a}"},
        )
        assert r_conc.status_code == 422
        assert r_conc.json()["code"] == "invalid_status_transition"

        # Ensure denied attempts left zero check-in history on confirmed_id
        async with platform_sessionmaker() as session:
            hist = (
                await session.execute(
                    select(AppointmentStatusHistory).where(
                        AppointmentStatusHistory.appointment_id == uuid.UUID(confirmed_id)
                    )
                )
            ).scalars().all()
            assert [h.to_status for h in hist] == [
                AppointmentStatus.PENDENTE.value,
                AppointmentStatus.CONFIRMADO.value,
            ]

            await session.execute(
                text("UPDATE clinics SET status = 'suspensa' WHERE id = :cid"),
                {"cid": uuid.UUID(str(data_a["clinic_id"]))},
            )
            await session.commit()

        # Suspended clinic -> 403 clinic_suspended
        r_susp = await client.post(
            f"/api/v1/appointments/{confirmed_id}/check-in",
            headers={"Authorization": f"Bearer {admin_a}"},
        )
        assert r_susp.status_code == 403
        assert r_susp.json()["code"] == "clinic_suspended"


@pytest.mark.asyncio
async def test_check_in_concurrency_serializes_with_for_update(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    data = await _seed_clinic_bundle("conc")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        admin_token = await _login(client, str(data["admin_email"]))
        rec_token = await _login(client, str(data["rec_email"]))
        appt_id = await _create_confirmed_appt(
            client,
            admin_token,
            prof_id=uuid.UUID(str(data["prof_id"])),
            service_id=uuid.UUID(str(data["service_id"])),
            patient_id=uuid.UUID(str(data["patient_id"])),
            starts_at=slot,
        )

        r1, r2 = await asyncio.gather(
            client.post(
                f"/api/v1/appointments/{appt_id}/check-in",
                headers={"Authorization": f"Bearer {rec_token}"},
            ),
            client.post(
                f"/api/v1/appointments/{appt_id}/check-in",
                headers={"Authorization": f"Bearer {rec_token}"},
            ),
        )
        statuses = sorted([r1.status_code, r2.status_code])
        assert statuses == [200, 422], f"Unexpected: {statuses} {r1.text} {r2.text}"
        failed = r1 if r1.status_code == 422 else r2
        assert failed.json()["code"] == "invalid_status_transition"

    async with platform_sessionmaker() as session:
        ci_hist = (
            await session.execute(
                select(AppointmentStatusHistory).where(
                    AppointmentStatusHistory.appointment_id == uuid.UUID(appt_id),
                    AppointmentStatusHistory.to_status
                    == AppointmentStatus.AGUARDANDO_ATENDIMENTO.value,
                )
            )
        ).scalars().all()
        assert len(ci_hist) == 1

        ci_audit = (
            await session.execute(
                select(AuditLog).where(
                    AuditLog.entity_id == uuid.UUID(appt_id),
                    AuditLog.action == "appointment.status_changed",
                )
            )
        ).scalars().all()
        assert len(ci_audit) == 2  # confirmado + aguardando_atendimento


@pytest.mark.asyncio
async def test_check_in_rolls_back_atomically_on_audit_or_history_failure(
    _ensure_migrated_schema: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await dispose_engines()
    data = await _seed_clinic_bundle("rollback")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot1 = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")
    slot2 = local_wall_time_to_utc(date(2027, 6, 7), time(10, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        admin_token = await _login(client, str(data["admin_email"]))
        appt_audit_fail = await _create_confirmed_appt(
            client,
            admin_token,
            prof_id=uuid.UUID(str(data["prof_id"])),
            service_id=uuid.UUID(str(data["service_id"])),
            patient_id=uuid.UUID(str(data["patient_id"])),
            starts_at=slot1,
        )
        appt_hist_fail = await _create_confirmed_appt(
            client,
            admin_token,
            prof_id=uuid.UUID(str(data["prof_id"])),
            service_id=uuid.UUID(str(data["service_id"])),
            patient_id=uuid.UUID(str(data["patient_id"])),
            starts_at=slot2,
        )

        # 1. Audit failure triggers full rollback
        async def _boom_audit(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("Simulated audit failure")

        with monkeypatch.context() as mp:
            mp.setattr(AuditService, "record", _boom_audit)
            with pytest.raises(RuntimeError, match="Simulated audit failure"):
                await client.post(
                    f"/api/v1/appointments/{appt_audit_fail}/check-in",
                    headers={"Authorization": f"Bearer {admin_token}"},
                )

        # 2. History failure triggers full rollback
        def _boom_history(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("Simulated history failure")

        with monkeypatch.context() as mp:
            mp.setattr(BookingRepository, "add_status_history", _boom_history)
            with pytest.raises(RuntimeError, match="Simulated history failure"):
                await client.post(
                    f"/api/v1/appointments/{appt_hist_fail}/check-in",
                    headers={"Authorization": f"Bearer {admin_token}"},
                )

    async with platform_sessionmaker() as session:
        for appt_id in (appt_audit_fail, appt_hist_fail):
            appt = (
                await session.execute(
                    select(Appointment).where(Appointment.id == uuid.UUID(appt_id))
                )
            ).scalar_one()
            assert appt.status == AppointmentStatus.CONFIRMADO.value

            hist = (
                await session.execute(
                    select(AppointmentStatusHistory).where(
                        AppointmentStatusHistory.appointment_id == uuid.UUID(appt_id),
                        AppointmentStatusHistory.to_status
                        == AppointmentStatus.AGUARDANDO_ATENDIMENTO.value,
                    )
                )
            ).scalars().all()
            assert len(hist) == 0
