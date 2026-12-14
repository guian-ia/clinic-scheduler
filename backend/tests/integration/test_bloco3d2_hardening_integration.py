from __future__ import annotations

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

from app.api.v1.public import get_notification_port, get_turnstile_verifier
from app.config.settings import clear_settings_cache, get_settings
from app.core.appointments import local_wall_time_to_utc
from app.core.clock import FixedClock, get_booking_clock, get_clock
from app.core.metrics import OTP_BUDGET_EXCEEDED_TOTAL
from app.database.redis import create_redis_client
from app.database.session import dispose_engines, platform_sessionmaker
from app.integrations.notifications import FakeNotificationAdapter
from app.integrations.turnstile import FakeTurnstileVerifier
from app.main import create_app
from app.models import (
    Clinic,
    Patient,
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
            keys.extend([key async for key in redis_client.scan_iter(match="otp:*")])
            keys.extend([key async for key in redis_client.scan_iter(match="dev:messages:*")])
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
                keys.extend([key async for key in redis_client.scan_iter(match="otp:*")])
                keys.extend([key async for key in redis_client.scan_iter(match="dev:messages:*")])
                if keys:
                    await redis_client.delete(*keys)
            finally:
                await redis_client.aclose()


async def _seed_clinic(suffix: str, *, status: str = "ativa") -> dict[str, str]:
    async with platform_sessionmaker() as session:
        plan = Plan(
            name=f"Plan-Hard-{suffix}-{uuid.uuid4().hex[:6]}",
            max_professionals=10,
            price_cents=19900,
        )
        session.add(plan)
        await session.flush()

        slug = f"hard-{suffix}-{uuid.uuid4().hex[:6]}"
        clinic = Clinic(
            name=f"Clínica Hardening {suffix}",
            slug=slug,
            plan_id=plan.id,
            timezone="America/Sao_Paulo",
            slot_step_minutes=30,
            min_booking_notice_minutes=0,
            booking_horizon_days=60,
            status=status,
        )
        session.add(clinic)
        await session.flush()

        prof_ok = Professional(
            clinic_id=clinic.id,
            display_name="Dra. Visível",
            public_bookable=True,
            active=True,
        )
        prof_hidden = Professional(
            clinic_id=clinic.id,
            display_name="Dr. Oculto",
            public_bookable=False,
            active=True,
        )
        prof_inactive = Professional(
            clinic_id=clinic.id,
            display_name="Dr. Inativo",
            public_bookable=True,
            active=False,
        )
        svc = Service(
            clinic_id=clinic.id,
            name="Consulta Hardening",
            duration_minutes=30,
            buffer_minutes=0,
            price_cents=20000,
            active=True,
        )
        session.add_all([prof_ok, prof_hidden, prof_inactive, svc])
        await session.flush()

        for p in (prof_ok, prof_hidden, prof_inactive):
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
                        start_time=time(8, 0),
                        end_time=time(18, 0),
                    )
                )
        await session.commit()
        return {
            "clinic_id": str(clinic.id),
            "slug": slug,
            "prof_ok_id": str(prof_ok.id),
            "prof_hidden_id": str(prof_hidden.id),
            "prof_inactive_id": str(prof_inactive.id),
            "svc_id": str(svc.id),
        }


@pytest.mark.asyncio
async def test_clinic_otp_hourly_and_daily_budget_and_independent_clinics(
    _ensure_migrated_schema: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await dispose_engines()
    clinic_a = await _seed_clinic("budget-a")
    clinic_b = await _seed_clinic("budget-b")
    monkeypatch.setenv("OTP_CLINIC_HOURLY_LIMIT", "2")
    monkeypatch.setenv("OTP_CLINIC_DAILY_LIMIT", "3")
    clear_settings_cache()

    fake_notif = FakeNotificationAdapter(env="test")
    app = create_app()
    app.dependency_overrides[get_notification_port] = lambda: fake_notif
    app.dependency_overrides[get_turnstile_verifier] = lambda: FakeTurnstileVerifier()

    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
        ):
            before = OTP_BUDGET_EXCEEDED_TOTAL.labels(clinic=clinic_a["clinic_id"])._value.get()
            for idx in range(2):
                r = await client.post(
                    f"/api/v1/public/clinics/{clinic_a['slug']}/otp",
                    json={
                        "phone_e164": f"+551193333000{idx}",
                        "turnstile_token": "ok",
                    },
                )
                assert r.status_code == 202

            # 3rd OTP in clinic A exceeds hourly limit (2)
            r_over = await client.post(
                f"/api/v1/public/clinics/{clinic_a['slug']}/otp",
                json={"phone_e164": "+5511933330009", "turnstile_token": "ok"},
            )
            assert r_over.status_code == 429
            assert "+5511933330009" not in r_over.text
            assert (
                OTP_BUDGET_EXCEEDED_TOTAL.labels(clinic=clinic_a["clinic_id"])._value.get()
                == before + 1
            )

            # Clinic B has its own independent budget
            r_b = await client.post(
                f"/api/v1/public/clinics/{clinic_b['slug']}/otp",
                json={"phone_e164": "+5511933330009", "turnstile_token": "ok"},
            )
            assert r_b.status_code == 202
    finally:
        clear_settings_cache()


@pytest.mark.asyncio
async def test_existing_patient_not_overwritten_and_hidden_professional_rejected(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    data = await _seed_clinic("pat-prot")
    phone = "+5511922220001"
    async with platform_sessionmaker() as session:
        session.add(
            Patient(
                clinic_id=uuid.UUID(data["clinic_id"]),
                full_name="Nome Original Protegido",
                phone_e164=phone,
                email="original@example.com",
            )
        )
        await session.commit()

    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")
    fake_notif = FakeNotificationAdapter(env="test")

    app = create_app()
    app.dependency_overrides[get_clock] = lambda: FixedClock(booking_now)
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    app.dependency_overrides[get_notification_port] = lambda: fake_notif
    app.dependency_overrides[get_turnstile_verifier] = lambda: FakeTurnstileVerifier()

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        # 1. Hidden, inactive, and nonexistent professional return identical 404
        avail_responses = []
        for pid in (
            data["prof_hidden_id"],
            data["prof_inactive_id"],
            str(uuid.uuid4()),
        ):
            r = await client.get(
                f"/api/v1/public/clinics/{data['slug']}/availability",
                params={
                    "professional_id": pid,
                    "service_id": data["svc_id"],
                    "from": date(2027, 6, 7).isoformat(),
                    "to": date(2027, 6, 7).isoformat(),
                },
            )
            assert r.status_code == 404
            avail_responses.append(r.json()["detail"])
        assert len(set(avail_responses)) == 1

        # 2. Existing patient's full_name and email are NOT overwritten by portal booking
        await client.post(
            f"/api/v1/public/clinics/{data['slug']}/otp",
            json={"phone_e164": phone, "turnstile_token": "ok"},
        )
        otp_code = fake_notif.sent_otps[-1]["code"]
        r_create = await client.post(
            f"/api/v1/public/clinics/{data['slug']}/appointments",
            json={
                "professional_id": data["prof_ok_id"],
                "service_id": data["svc_id"],
                "starts_at": slot.isoformat(),
                "full_name": "Tentativa Sobrescrita",
                "phone_e164": phone,
                "email": "tentativa@example.com",
                "otp_code": otp_code,
                "consent_booking": True,
            },
        )
        assert r_create.status_code == 201
        body = r_create.json()
        assert "Nome Original Protegido" not in str(body)
        assert phone not in str(body)
        assert "original@example.com" not in str(body)

    async with platform_sessionmaker() as session:
        patient = (
            await session.execute(
                select(Patient).where(
                    Patient.clinic_id == uuid.UUID(data["clinic_id"]),
                    Patient.phone_e164 == phone,
                )
            )
        ).scalar_one()
        assert patient.full_name == "Nome Original Protegido"
        assert patient.email == "original@example.com"


@pytest.mark.asyncio
async def test_trusted_proxies_controls_x_forwarded_for_rate_limiting(
    _ensure_migrated_schema: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await dispose_engines()
    data = await _seed_clinic("xff")
    monkeypatch.setattr("app.services.public_portal._OTP_IP_RATE_LIMIT_MAX", 1)

    # Case 1: TRUSTED_PROXIES empty -> X-Forwarded-For is ignored; peer IP 127.0.0.1 is limited
    monkeypatch.setenv("TRUSTED_PROXIES", "")
    clear_settings_cache()
    app1 = create_app()
    app1.dependency_overrides[get_notification_port] = lambda: FakeNotificationAdapter(env="test")
    app1.dependency_overrides[get_turnstile_verifier] = lambda: FakeTurnstileVerifier()
    try:
        async with (
            app1.router.lifespan_context(app1),
            AsyncClient(transport=ASGITransport(app=app1), base_url="http://test") as client,
        ):
            r1 = await client.post(
                f"/api/v1/public/clinics/{data['slug']}/otp",
                headers={"X-Forwarded-For": "203.0.113.10"},
                json={"phone_e164": "+5511911110001", "turnstile_token": "ok"},
            )
            r2 = await client.post(
                f"/api/v1/public/clinics/{data['slug']}/otp",
                headers={"X-Forwarded-For": "203.0.113.11"},
                json={"phone_e164": "+5511911110002", "turnstile_token": "ok"},
            )
            assert r1.status_code == 202
            assert r2.status_code == 429
    finally:
        clear_settings_cache()

    # Case 2: TRUSTED_PROXIES includes 127.0.0.1/32 -> distinct XFF IPs get separate buckets
    redis_url = get_settings().REDIS_URL
    assert redis_url is not None
    rc = create_redis_client(redis_url.get_secret_value())
    try:
        for k in [key async for key in rc.scan_iter(match="rl:*")]:
            await rc.delete(k)
    finally:
        await rc.aclose()

    monkeypatch.setenv("TRUSTED_PROXIES", "127.0.0.1/32")
    clear_settings_cache()
    app2 = create_app()
    app2.dependency_overrides[get_notification_port] = lambda: FakeNotificationAdapter(env="test")
    app2.dependency_overrides[get_turnstile_verifier] = lambda: FakeTurnstileVerifier()
    try:
        async with (
            app2.router.lifespan_context(app2),
            AsyncClient(transport=ASGITransport(app=app2), base_url="http://test") as client,
        ):
            r1 = await client.post(
                f"/api/v1/public/clinics/{data['slug']}/otp",
                headers={"X-Forwarded-For": "203.0.113.20"},
                json={"phone_e164": "+5511911110003", "turnstile_token": "ok"},
            )
            r2 = await client.post(
                f"/api/v1/public/clinics/{data['slug']}/otp",
                headers={"X-Forwarded-For": "203.0.113.21"},
                json={"phone_e164": "+5511911110004", "turnstile_token": "ok"},
            )
            assert r1.status_code == 202
            assert r2.status_code == 202
    finally:
        clear_settings_cache()


@pytest.mark.asyncio
async def test_dev_messages_redis_list_and_lock_timeout_from_held_lock(
    _ensure_migrated_schema: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await dispose_engines()
    data = await _seed_clinic("lock-to")

    # 1. FakeNotificationAdapter writes to dev:messages:{clinic_id} with short TTL
    redis_url = get_settings().REDIS_URL
    assert redis_url is not None
    rc = create_redis_client(redis_url.get_secret_value())
    try:
        adapter = FakeNotificationAdapter(env="test", redis_client=rc, ttl_seconds=60)
        await adapter.send_otp(
            clinic_id=uuid.UUID(data["clinic_id"]),
            clinic_name="Clínica Dev",
            phone_e164="+5511900001111",
            code="778899",
        )
        key = f"dev:messages:{data['clinic_id']}"
        items = await rc.lrange(key, 0, 5)
        ttl = await rc.ttl(key)
        assert len(items) == 1
        assert "778899" in items[0]
        assert 0 < ttl <= 60
    finally:
        await rc.aclose()

    # 2. Verify lock_timeout (55P03 -> 409) when another DB connection holds advisory lock
    from app.services.bookings import compute_booking_lock_keys

    lock_key = compute_booking_lock_keys(
        professional_id=uuid.UUID(data["prof_ok_id"]),
        room_ids=[],
    )[0]
    monkeypatch.setenv("BOOKING_LOCK_TIMEOUT_SECONDS", "0.5")
    clear_settings_cache()
    booking_now = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    slot = local_wall_time_to_utc(date(2027, 6, 7), time(9, 0), "America/Sao_Paulo")
    fake_notif = FakeNotificationAdapter(env="test")
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: FixedClock(booking_now)
    app.dependency_overrides[get_booking_clock] = lambda: FixedClock(booking_now)
    app.dependency_overrides[get_notification_port] = lambda: fake_notif
    app.dependency_overrides[get_turnstile_verifier] = lambda: FakeTurnstileVerifier()

    try:
        async with platform_sessionmaker() as holder_session, holder_session.begin():
            await holder_session.execute(
                text("SELECT pg_advisory_xact_lock(:k)"),
                {"k": lock_key},
            )
            async with (
                app.router.lifespan_context(app),
                AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
            ):
                await client.post(
                    f"/api/v1/public/clinics/{data['slug']}/otp",
                    json={"phone_e164": "+5511900002222", "turnstile_token": "ok"},
                )
                otp_code = fake_notif.sent_otps[-1]["code"]
                r_lt = await client.post(
                    f"/api/v1/public/clinics/{data['slug']}/appointments",
                    json={
                        "professional_id": data["prof_ok_id"],
                        "service_id": data["svc_id"],
                        "starts_at": slot.isoformat(),
                        "full_name": "Teste Lock Timeout",
                        "phone_e164": "+5511900002222",
                        "otp_code": otp_code,
                        "consent_booking": True,
                    },
                )
                assert r_lt.status_code == 409
                assert r_lt.json()["code"] == "slot_unavailable"
    finally:
        clear_settings_cache()
