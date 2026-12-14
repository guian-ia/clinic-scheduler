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
from sqlalchemy import select

from app.api.v1.public import get_notification_port, get_turnstile_verifier
from app.config.settings import get_settings
from app.core.appointments import AppointmentStatus, local_wall_time_to_utc
from app.core.clock import FixedClock, get_booking_clock, get_clock
from app.core.errors import ServiceUnavailableError
from app.database.redis import create_redis_client
from app.database.session import dispose_engines, platform_sessionmaker
from app.integrations.notifications import FakeNotificationAdapter
from app.integrations.turnstile import FakeTurnstileVerifier
from app.main import create_app
from app.models import (
    Appointment,
    AppointmentStatusHistory,
    Clinic,
    Patient,
    PatientConsent,
    Plan,
    Professional,
    ProfessionalService,
    Service,
    WorkingHour,
)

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


async def _seed_public_clinic(
    *,
    suffix: str,
    status: str = "ativa",
    max_appointments_month: int | None = None,
) -> dict[str, str]:
    async with platform_sessionmaker() as session:
        plan = Plan(
            name=f"Plan-3D2-{suffix}-{uuid.uuid4().hex[:6]}",
            max_professionals=10,
            max_appointments_month=max_appointments_month,
            price_cents=19900,
        )
        session.add(plan)
        await session.flush()

        slug = f"pub3d2-{suffix}-{uuid.uuid4().hex[:6]}"
        clinic = Clinic(
            name=f"Clínica 3D2 {suffix}",
            slug=slug,
            plan_id=plan.id,
            timezone="America/Sao_Paulo",
            slot_step_minutes=30,
            min_booking_notice_minutes=60,
            booking_horizon_days=60,
            min_cancel_notice_minutes=120,
            status=status,
        )
        session.add(clinic)
        await session.flush()

        prof = Professional(
            clinic_id=clinic.id,
            display_name="Dra. Laura Portal",
            public_bookable=True,
            active=True,
        )
        svc = Service(
            clinic_id=clinic.id,
            name="Consulta Portal",
            duration_minutes=30,
            buffer_minutes=0,
            price_cents=20000,
            active=True,
        )
        session.add_all([prof, svc])
        await session.flush()

        session.add(
            ProfessionalService(
                clinic_id=clinic.id,
                professional_id=prof.id,
                service_id=svc.id,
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
        await session.commit()

        return {
            "clinic_id": str(clinic.id),
            "slug": slug,
            "prof_id": str(prof.id),
            "svc_id": str(svc.id),
        }


@pytest.mark.asyncio
async def test_public_otp_anti_enumeration_rate_limit_and_delivery_failure_cleanup(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    data = await _seed_public_clinic(suffix="otp-rl")
    phone_existing = "+5511999990001"
    phone_new = "+5511999990002"

    async with platform_sessionmaker() as session:
        session.add(
            Patient(
                clinic_id=uuid.UUID(data["clinic_id"]),
                full_name="Paciente Existente",
                phone_e164=phone_existing,
            )
        )
        await session.commit()

    fake_notif = FakeNotificationAdapter()
    app = create_app()
    app.dependency_overrides[get_notification_port] = lambda: fake_notif
    app.dependency_overrides[get_turnstile_verifier] = lambda: FakeTurnstileVerifier()

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        r_exist = await client.post(
            f"/api/v1/public/clinics/{data['slug']}/otp",
            json={"phone_e164": phone_existing, "turnstile_token": "valid-tok"},
        )
        r_new = await client.post(
            f"/api/v1/public/clinics/{data['slug']}/otp",
            json={"phone_e164": phone_new, "turnstile_token": "valid-tok"},
        )
        assert r_exist.status_code == 202
        assert r_new.status_code == 202
        assert r_exist.json() == r_new.json()
        assert "code" not in r_exist.json()
        assert r_exist.headers.get("cache-control") == "no-store"

        # Invalid Turnstile -> 403
        r_bad_cap = await client.post(
            f"/api/v1/public/clinics/{data['slug']}/otp",
            json={"phone_e164": phone_new, "turnstile_token": "invalid-turnstile"},
        )
        assert r_bad_cap.status_code == 403

        # Delivery failure removes OTP from Redis and returns 503
        class _FailingNotif(FakeNotificationAdapter):
            async def send_otp(
                self,
                *,
                clinic_name: str,
                phone_e164: str,
                code: str,
                clinic_id: uuid.UUID | None = None,
            ) -> None:
                raise ServiceUnavailableError("WhatsApp down")

        app.dependency_overrides[get_notification_port] = lambda: _FailingNotif()
        phone_fail = "+5511999990003"
        r_fail = await client.post(
            f"/api/v1/public/clinics/{data['slug']}/otp",
            json={"phone_e164": phone_fail, "turnstile_token": "valid-tok"},
        )
        assert r_fail.status_code == 503

        redis_url = get_settings().REDIS_URL
        assert redis_url is not None
        redis_client = create_redis_client(redis_url.get_secret_value())
        try:
            keys = [key async for key in redis_client.scan_iter(match="otp:*")]
            # Only the 2 successful OTPs exist; phone_fail was cleaned up
            assert len(keys) == 2
        finally:
            await redis_client.aclose()

        # Phone rate limit (5 OTPs/hour per clinic+phone)
        app.dependency_overrides[get_notification_port] = lambda: fake_notif
        phone_rl = "+5511999990004"
        for _ in range(5):
            ok = await client.post(
                f"/api/v1/public/clinics/{data['slug']}/otp",
                json={"phone_e164": phone_rl, "turnstile_token": "valid-tok"},
            )
            assert ok.status_code == 202
        blocked = await client.post(
            f"/api/v1/public/clinics/{data['slug']}/otp",
            json={"phone_e164": phone_rl, "turnstile_token": "valid-tok"},
        )
        assert blocked.status_code == 429


@pytest.mark.asyncio
async def test_public_booking_create_otp_reuse_patient_upsert_and_cross_tenant(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    clinic_a = await _seed_public_clinic(suffix="bk-a", status="inadimplente")
    clinic_b = await _seed_public_clinic(suffix="bk-b", status="ativa")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot_1 = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")
    slot_2 = local_wall_time_to_utc(date(2027, 6, 7), time(10, 0), "America/Sao_Paulo")

    fake_notif = FakeNotificationAdapter()
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: FixedClock(booking_now)
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    app.dependency_overrides[get_notification_port] = lambda: fake_notif
    app.dependency_overrides[get_turnstile_verifier] = lambda: FakeTurnstileVerifier()

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        phone = "+5511988881111"
        r_otp = await client.post(
            f"/api/v1/public/clinics/{clinic_a['slug']}/otp",
            json={"phone_e164": phone, "turnstile_token": "valid"},
        )
        assert r_otp.status_code == 202
        otp_code = fake_notif.sent_otps[-1]["code"]

        # Invalid OTP does not create appointment
        bad_create = await client.post(
            f"/api/v1/public/clinics/{clinic_a['slug']}/appointments",
            json={
                "professional_id": clinic_a["prof_id"],
                "service_id": clinic_a["svc_id"],
                "starts_at": slot_1.isoformat(),
                "full_name": "João Portal",
                "phone_e164": phone,
                "otp_code": "000000" if otp_code != "000000" else "999999",
                "consent_booking": True,
            },
        )
        assert bad_create.status_code == 422
        assert bad_create.json()["code"] == "invalid_or_expired_otp"

        # Valid OTP creates appointment in inadimplente clinic (token NOT in response)
        ok_create = await client.post(
            f"/api/v1/public/clinics/{clinic_a['slug']}/appointments",
            json={
                "professional_id": clinic_a["prof_id"],
                "service_id": clinic_a["svc_id"],
                "starts_at": slot_1.isoformat(),
                "full_name": "João Portal",
                "phone_e164": phone,
                "email": "joao@example.com",
                "otp_code": otp_code,
                "consent_booking": True,
                "consent_whatsapp": True,
            },
        )
        assert ok_create.status_code == 201, ok_create.text
        body = ok_create.json()
        assert body["status"] == AppointmentStatus.PENDENTE.value
        assert "token" not in body
        assert "token_hash" not in body
        assert "phone_e164" not in body

        # Reusing same OTP is blocked
        replay_create = await client.post(
            f"/api/v1/public/clinics/{clinic_a['slug']}/appointments",
            json={
                "professional_id": clinic_a["prof_id"],
                "service_id": clinic_a["svc_id"],
                "starts_at": slot_2.isoformat(),
                "full_name": "João Portal",
                "phone_e164": phone,
                "otp_code": otp_code,
                "consent_booking": True,
            },
        )
        assert replay_create.status_code == 422

        # Same phone in clinic B creates isolated patient in clinic B
        r_otp_b = await client.post(
            f"/api/v1/public/clinics/{clinic_b['slug']}/otp",
            json={"phone_e164": phone, "turnstile_token": "valid"},
        )
        assert r_otp_b.status_code == 202
        otp_b = fake_notif.sent_otps[-1]["code"]
        ok_b = await client.post(
            f"/api/v1/public/clinics/{clinic_b['slug']}/appointments",
            json={
                "professional_id": clinic_b["prof_id"],
                "service_id": clinic_b["svc_id"],
                "starts_at": slot_1.isoformat(),
                "full_name": "João Clínica B",
                "phone_e164": phone,
                "otp_code": otp_b,
                "consent_booking": True,
            },
        )
        assert ok_b.status_code == 201

    async with platform_sessionmaker() as session:
        patients = (
            await session.execute(
                select(Patient).where(
                    Patient.phone_e164 == phone,
                    Patient.clinic_id.in_(
                        [
                            uuid.UUID(clinic_a["clinic_id"]),
                            uuid.UUID(clinic_b["clinic_id"]),
                        ]
                    ),
                )
            )
        ).scalars().all()
        assert len(patients) == 2
        assert {str(p.clinic_id) for p in patients} == {
            clinic_a["clinic_id"],
            clinic_b["clinic_id"],
        }

        appt_a = (
            await session.execute(
                select(Appointment).where(Appointment.id == uuid.UUID(body["id"]))
            )
        ).scalar_one()
        assert appt_a.source == "portal"
        assert appt_a.token_hash is not None
        assert len(appt_a.token_hash) == 64
        assert appt_a.token_expires_at == slot_1

        consents = (
            await session.execute(
                select(PatientConsent).where(PatientConsent.patient_id == appt_a.patient_id)
            )
        ).scalars().all()
        assert {c.purpose for c in consents} == {"agendamento", "whatsapp_lembretes"}

        hist = (
            await session.execute(
                select(AppointmentStatusHistory).where(
                    AppointmentStatusHistory.appointment_id == appt_a.id
                )
            )
        ).scalars().all()
        assert len(hist) == 1


@pytest.mark.asyncio
async def test_public_booking_concurrency_slot_and_monthly_plan_limit_and_pending_cap(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    # Plan with max_appointments_month = 2
    data = await _seed_public_clinic(suffix="limits", max_appointments_month=2)
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot_1 = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")
    slot_2 = local_wall_time_to_utc(date(2027, 6, 7), time(10, 0), "America/Sao_Paulo")
    slot_3 = local_wall_time_to_utc(date(2027, 6, 7), time(11, 0), "America/Sao_Paulo")

    fake_notif = FakeNotificationAdapter()
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: FixedClock(booking_now)
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    app.dependency_overrides[get_notification_port] = lambda: fake_notif
    app.dependency_overrides[get_turnstile_verifier] = lambda: FakeTurnstileVerifier()

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        # 1. Concurrent booking on same slot by two different phones -> one 201, one 409
        p1, p2 = "+5511977770001", "+5511977770002"
        await client.post(
            f"/api/v1/public/clinics/{data['slug']}/otp",
            json={"phone_e164": p1, "turnstile_token": "valid"},
        )
        otp1 = fake_notif.sent_otps[-1]["code"]
        await client.post(
            f"/api/v1/public/clinics/{data['slug']}/otp",
            json={"phone_e164": p2, "turnstile_token": "valid"},
        )
        otp2 = fake_notif.sent_otps[-1]["code"]

        r1, r2 = await asyncio.gather(
            client.post(
                f"/api/v1/public/clinics/{data['slug']}/appointments",
                json={
                    "professional_id": data["prof_id"],
                    "service_id": data["svc_id"],
                    "starts_at": slot_1.isoformat(),
                    "full_name": "Paciente Um",
                    "phone_e164": p1,
                    "otp_code": otp1,
                    "consent_booking": True,
                },
            ),
            client.post(
                f"/api/v1/public/clinics/{data['slug']}/appointments",
                json={
                    "professional_id": data["prof_id"],
                    "service_id": data["svc_id"],
                    "starts_at": slot_1.isoformat(),
                    "full_name": "Paciente Dois",
                    "phone_e164": p2,
                    "otp_code": otp2,
                    "consent_booking": True,
                },
            ),
        )
        assert sorted([r1.status_code, r2.status_code]) == [201, 409]

        # 2. Second appointment in the month succeeds (total = 2 == max_appointments_month)
        p3 = "+5511977770003"
        await client.post(
            f"/api/v1/public/clinics/{data['slug']}/otp",
            json={"phone_e164": p3, "turnstile_token": "valid"},
        )
        otp3 = fake_notif.sent_otps[-1]["code"]
        r3 = await client.post(
            f"/api/v1/public/clinics/{data['slug']}/appointments",
            json={
                "professional_id": data["prof_id"],
                "service_id": data["svc_id"],
                "starts_at": slot_2.isoformat(),
                "full_name": "Paciente Três",
                "phone_e164": p3,
                "otp_code": otp3,
                "consent_booking": True,
            },
        )
        assert r3.status_code == 201

        # 3. Third appointment in the month blocked by max_appointments_month (402)
        p4 = "+5511977770004"
        await client.post(
            f"/api/v1/public/clinics/{data['slug']}/otp",
            json={"phone_e164": p4, "turnstile_token": "valid"},
        )
        otp4 = fake_notif.sent_otps[-1]["code"]
        r4 = await client.post(
            f"/api/v1/public/clinics/{data['slug']}/appointments",
            json={
                "professional_id": data["prof_id"],
                "service_id": data["svc_id"],
                "starts_at": slot_3.isoformat(),
                "full_name": "Paciente Quatro",
                "phone_e164": p4,
                "otp_code": otp4,
                "consent_booking": True,
            },
        )
        assert r4.status_code == 402
        assert r4.json()["code"] == "plan_limit_reached"


@pytest.mark.asyncio
async def test_public_booking_pending_cap_per_phone_and_suspended_clinic(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    data = await _seed_public_clinic(suffix="pend-cap", max_appointments_month=None)
    susp = await _seed_public_clinic(suffix="susp", status="suspensa")
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)

    fake_notif = FakeNotificationAdapter()
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: FixedClock(booking_now)
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    app.dependency_overrides[get_notification_port] = lambda: fake_notif
    app.dependency_overrides[get_turnstile_verifier] = lambda: FakeTurnstileVerifier()

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        phone = "+5511966660001"
        for hour in (9, 10, 11):
            await client.post(
                f"/api/v1/public/clinics/{data['slug']}/otp",
                json={"phone_e164": phone, "turnstile_token": "valid"},
            )
            otp_code = fake_notif.sent_otps[-1]["code"]
            slot = local_wall_time_to_utc(date(2027, 6, 7), time(hour, 0), "America/Sao_Paulo")
            resp = await client.post(
                f"/api/v1/public/clinics/{data['slug']}/appointments",
                json={
                    "professional_id": data["prof_id"],
                    "service_id": data["svc_id"],
                    "starts_at": slot.isoformat(),
                    "full_name": "Paciente Limite",
                    "phone_e164": phone,
                    "otp_code": otp_code,
                    "consent_booking": True,
                },
            )
            assert resp.status_code == 201

        # 4th pending appointment for same phone -> 422
        await client.post(
            f"/api/v1/public/clinics/{data['slug']}/otp",
            json={"phone_e164": phone, "turnstile_token": "valid"},
        )
        otp4 = fake_notif.sent_otps[-1]["code"]
        slot4 = local_wall_time_to_utc(date(2027, 6, 7), time(12, 0), "America/Sao_Paulo")
        r_cap = await client.post(
            f"/api/v1/public/clinics/{data['slug']}/appointments",
            json={
                "professional_id": data["prof_id"],
                "service_id": data["svc_id"],
                "starts_at": slot4.isoformat(),
                "full_name": "Paciente Limite",
                "phone_e164": phone,
                "otp_code": otp4,
                "consent_booking": True,
            },
        )
        assert r_cap.status_code == 422
        assert r_cap.json()["code"] == "pending_appointments_limit_reached"

        # Suspended clinic -> 403 clinic_unavailable
        r_susp = await client.post(
            f"/api/v1/public/clinics/{susp['slug']}/otp",
            json={"phone_e164": phone, "turnstile_token": "valid"},
        )
        assert r_susp.status_code == 403
        assert r_susp.json()["code"] == "clinic_unavailable"
