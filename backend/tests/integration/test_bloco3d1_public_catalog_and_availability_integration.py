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
from sqlalchemy import select

from app.config.settings import get_settings
from app.core.clock import FixedClock, get_clock
from app.database.redis import create_redis_client
from app.database.session import dispose_engines, platform_sessionmaker
from app.main import create_app
from app.models import (
    Clinic,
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
                if keys:
                    await redis_client.delete(*keys)
            finally:
                await redis_client.aclose()


async def _seed_clinic_with_status(
    *,
    suffix: str,
    status: str,
    timezone_name: str = "America/Sao_Paulo",
) -> dict[str, str]:
    async with platform_sessionmaker() as session:
        plan = (
            await session.execute(select(Plan).where(Plan.name == "Plan-3D1"))
        ).scalar_one_or_none()
        if plan is None:
            plan = Plan(name="Plan-3D1", max_professionals=10, price_cents=19900)
            session.add(plan)
            await session.flush()

        slug = f"pub-{suffix}-{uuid.uuid4().hex[:6]}"
        clinic = Clinic(
            name=f"Clínica Pública {suffix}",
            slug=slug,
            plan_id=plan.id,
            timezone=timezone_name,
            slot_step_minutes=30,
            min_booking_notice_minutes=60,
            booking_horizon_days=30,
            min_cancel_notice_minutes=120,
            status=status,
        )
        session.add(clinic)
        await session.flush()

        prof_active = Professional(
            clinic_id=clinic.id,
            display_name="Dra. Beatriz Ativa",
            registration_number="CRM-SP 1111",
            public_bookable=True,
            active=True,
        )
        prof_hidden = Professional(
            clinic_id=clinic.id,
            display_name="Dr. Oculto Portal",
            public_bookable=False,
            active=True,
        )
        prof_inactive = Professional(
            clinic_id=clinic.id,
            display_name="Dr. Inativo",
            public_bookable=True,
            active=False,
        )
        session.add_all([prof_active, prof_hidden, prof_inactive])

        svc_active = Service(
            clinic_id=clinic.id,
            name="Consulta Clínica",
            duration_minutes=30,
            buffer_minutes=0,
            price_cents=25000,
            active=True,
        )
        svc_inactive = Service(
            clinic_id=clinic.id,
            name="Serviço Inativo",
            duration_minutes=30,
            buffer_minutes=0,
            price_cents=10000,
            active=False,
        )
        session.add_all([svc_active, svc_inactive])
        await session.flush()

        session.add(
            ProfessionalService(
                clinic_id=clinic.id,
                professional_id=prof_active.id,
                service_id=svc_active.id,
            )
        )
        session.add(
            WorkingHour(
                clinic_id=clinic.id,
                professional_id=prof_active.id,
                weekday=0,
                start_time=time(8, 0),
                end_time=time(12, 0),
            )
        )
        await session.commit()

        return {
            "clinic_id": str(clinic.id),
            "slug": slug,
            "prof_active_id": str(prof_active.id),
            "prof_hidden_id": str(prof_hidden.id),
            "prof_inactive_id": str(prof_inactive.id),
            "svc_active_id": str(svc_active.id),
            "svc_inactive_id": str(svc_inactive.id),
        }


@pytest.mark.asyncio
async def test_public_clinic_statuses_and_missing_slug(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    ativa = await _seed_clinic_with_status(suffix="ativa", status="ativa")
    trial = await _seed_clinic_with_status(suffix="trial", status="trial")
    inad = await _seed_clinic_with_status(suffix="inad", status="inadimplente")
    susp = await _seed_clinic_with_status(suffix="susp", status="suspensa")

    app = create_app()
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        for item in (ativa, trial, inad):
            resp = await client.get(f"/api/v1/public/clinics/{item['slug']}")
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["slug"] == item["slug"]
            assert "status" not in body
            assert "plan_id" not in body
            assert resp.headers.get("referrer-policy") == "no-referrer"

        susp_resp = await client.get(f"/api/v1/public/clinics/{susp['slug']}")
        assert susp_resp.status_code == 403
        assert susp_resp.json()["code"] == "clinic_unavailable"

        susp_cat = await client.get(f"/api/v1/public/clinics/{susp['slug']}/catalog")
        assert susp_cat.status_code == 403
        assert susp_cat.json()["code"] == "clinic_unavailable"

        missing_resp = await client.get("/api/v1/public/clinics/slug-inexistente-999")
        assert missing_resp.status_code == 404
        assert missing_resp.json()["code"] == "clinic_not_found"


@pytest.mark.asyncio
async def test_public_catalog_filters_active_bookable_and_isolates_tenants(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    clinic_a = await _seed_clinic_with_status(suffix="cat-a", status="ativa")
    clinic_b = await _seed_clinic_with_status(suffix="cat-b", status="ativa")

    app = create_app()
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        resp_a = await client.get(f"/api/v1/public/clinics/{clinic_a['slug']}/catalog")
        assert resp_a.status_code == 200, resp_a.text
        body_a = resp_a.json()

        prof_ids = [p["id"] for p in body_a["professionals"]]
        svc_ids = [s["id"] for s in body_a["services"]]
        assert prof_ids == [clinic_a["prof_active_id"]]
        assert svc_ids == [clinic_a["svc_active_id"]]
        assert clinic_b["prof_active_id"] not in prof_ids
        assert clinic_b["svc_active_id"] not in svc_ids
        assert "user_id" not in body_a["professionals"][0]


@pytest.mark.asyncio
async def test_public_availability_uses_clinic_timezone_and_no_store_headers(
    _ensure_migrated_schema: None,
) -> None:
    await dispose_engines()
    manaus = await _seed_clinic_with_status(
        suffix="manaus",
        status="ativa",
        timezone_name="America/Manaus",
    )
    # 2027-06-07 is a Monday (weekday=0). 09:00 UTC = 05:00 Manaus (-04:00)
    fixed_now = datetime(2027, 6, 7, 9, 0, tzinfo=UTC)

    app = create_app()
    app.dependency_overrides[get_clock] = lambda: FixedClock(fixed_now)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        resp = await client.get(
            f"/api/v1/public/clinics/{manaus['slug']}/availability",
            params={
                "professional_id": manaus["prof_active_id"],
                "service_id": manaus["svc_active_id"],
                "from": date(2027, 6, 7).isoformat(),
                "to": date(2027, 6, 7).isoformat(),
            },
        )
        assert resp.status_code == 200, resp.text
        assert resp.headers.get("cache-control") == "no-store"
        assert resp.headers.get("referrer-policy") == "no-referrer"
        body = resp.json()
        assert body["timezone"] == "America/Manaus"
        # First working window 08:00-12:00 Manaus = 12:00-16:00 UTC
        assert body["slots"][0]["starts_at"].startswith("2027-06-07T12:00:00")


@pytest.mark.asyncio
async def test_public_endpoints_enforce_ip_rate_limiting(
    _ensure_migrated_schema: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await dispose_engines()
    clinic = await _seed_clinic_with_status(suffix="rl", status="ativa")
    monkeypatch.setattr("app.api.v1.public._PUBLIC_READ_RATE_LIMIT_MAX", 2)

    app = create_app()
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        r1 = await client.get(f"/api/v1/public/clinics/{clinic['slug']}")
        r2 = await client.get(f"/api/v1/public/clinics/{clinic['slug']}")
        r3 = await client.get(f"/api/v1/public/clinics/{clinic['slug']}")
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r3.status_code == 429
        assert r3.json()["code"] == "rate_limit_exceeded"
        assert "retry-after" in r3.headers
