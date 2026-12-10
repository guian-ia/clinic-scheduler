from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select, text

from app.config.settings import get_settings
from app.core.appointments import AppointmentStatus, local_wall_time_to_utc
from app.core.clock import FixedClock, get_booking_clock
from app.core.rbac import Role
from app.core.security import hash_password
from app.database.redis import create_redis_client
from app.database.session import (
    dispose_engines,
    get_tenant_engine,
    platform_sessionmaker,
    tenant_sessionmaker,
)
from app.main import create_app
from app.models import (
    Appointment,
    Clinic,
    Patient,
    Plan,
    Professional,
    ProfessionalService,
    Service,
    User,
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


async def _seed_read_clinic(
    *,
    timezone_name: str = "America/Sao_Paulo",
) -> dict[str, str]:
    suffix = uuid.uuid4().hex[:8]
    password = "SenhaForte#2026"
    pw_hash = hash_password(password)
    plan_id = uuid.uuid4()
    clinic_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    recep_contact_id = uuid.uuid4()
    recep_no_contact_id = uuid.uuid4()
    prof1_user_id = uuid.uuid4()
    prof1_id = uuid.uuid4()
    prof2_id = uuid.uuid4()
    svc_id = uuid.uuid4()
    pat1_id = uuid.uuid4()
    pat2_id = uuid.uuid4()

    async with platform_sessionmaker() as session, session.begin():
        session.add(Plan(id=plan_id, name=f"plan-3c32-{suffix}", price_cents=19900))
        await session.flush()
        session.add(
            Clinic(
                id=clinic_id,
                slug=f"c3c32-{suffix}",
                name="Clínica 3C.3.2",
                timezone=timezone_name,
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
                    full_name="Admin 3C32",
                    role=Role.CLINIC_ADMIN.value,
                    active=True,
                ),
                User(
                    id=recep_contact_id,
                    clinic_id=clinic_id,
                    email=f"recep-c-{suffix}@clinica.dev",
                    password_hash=pw_hash,
                    full_name="Recepção Contato",
                    role=Role.RECEPTIONIST.value,
                    permissions={"can_view_patient_contact": True},
                    active=True,
                ),
                User(
                    id=recep_no_contact_id,
                    clinic_id=clinic_id,
                    email=f"recep-nc-{suffix}@clinica.dev",
                    password_hash=pw_hash,
                    full_name="Recepção Sem Contato",
                    role=Role.RECEPTIONIST.value,
                    permissions={"can_view_patient_contact": False},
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
                ProfessionalService(
                    clinic_id=clinic_id, professional_id=prof2_id, service_id=svc_id
                ),
                Patient(
                    id=pat1_id,
                    clinic_id=clinic_id,
                    full_name="Paciente Um",
                    phone_e164="+5511999990001",
                    email="pat1@clinica.dev",
                ),
                Patient(
                    id=pat2_id,
                    clinic_id=clinic_id,
                    full_name="Paciente Dois",
                    phone_e164="+5511999990002",
                    email="pat2@clinica.dev",
                ),
            ]
        )
        for weekday in range(7):
            for pid in (prof1_id, prof2_id):
                session.add(
                    WorkingHour(
                        clinic_id=clinic_id,
                        professional_id=pid,
                        weekday=weekday,
                        start_time=time(7, 0),
                        end_time=time(19, 0),
                    )
                )

    return {
        "clinic_id": str(clinic_id),
        "admin_email": f"admin-{suffix}@clinica.dev",
        "recep_c_email": f"recep-c-{suffix}@clinica.dev",
        "recep_nc_email": f"recep-nc-{suffix}@clinica.dev",
        "prof1_email": f"prof1-{suffix}@clinica.dev",
        "password": password,
        "prof1_id": str(prof1_id),
        "prof2_id": str(prof2_id),
        "svc_id": str(svc_id),
        "pat1_id": str(pat1_id),
        "pat2_id": str(pat2_id),
    }


async def _login(client: AsyncClient, email: str, password: str) -> str:
    res = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200
    return str(res.json()["access_token"])


async def test_list_and_detail_rbac_contact_masking_pagination_and_isolation(
    _ensure_migrated_schema: None,
) -> None:
    clinic_a = await _seed_read_clinic(timezone_name="America/Sao_Paulo")
    clinic_b = await _seed_read_clinic(timezone_name="America/Sao_Paulo")
    now_utc = datetime(2027, 6, 7, 10, 0, tzinfo=UTC)
    clock = FixedClock(now_utc)
    day_a = date(2027, 6, 7)

    s1 = local_wall_time_to_utc(day_a, time(9, 0), "America/Sao_Paulo")
    s2 = local_wall_time_to_utc(day_a, time(10, 0), "America/Sao_Paulo")
    s3 = local_wall_time_to_utc(day_a + timedelta(days=1), time(11, 0), "America/Sao_Paulo")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: clock
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        tok_admin = await _login(client, clinic_a["admin_email"], clinic_a["password"])
        tok_rc = await _login(client, clinic_a["recep_c_email"], clinic_a["password"])
        tok_rnc = await _login(client, clinic_a["recep_nc_email"], clinic_a["password"])
        tok_p1 = await _login(client, clinic_a["prof1_email"], clinic_a["password"])
        tok_b = await _login(client, clinic_b["admin_email"], clinic_b["password"])

        # Create 3 appointments in clinic A (2 for prof1, 1 for prof2)
        a1 = (
            await client.post(
                "/api/v1/appointments",
                headers={"Authorization": f"Bearer {tok_admin}"},
                json={
                    "patient_id": clinic_a["pat1_id"],
                    "professional_id": clinic_a["prof1_id"],
                    "service_id": clinic_a["svc_id"],
                    "starts_at": s1.isoformat(),
                },
            )
        ).json()["id"]
        a2 = (
            await client.post(
                "/api/v1/appointments",
                headers={"Authorization": f"Bearer {tok_admin}"},
                json={
                    "patient_id": clinic_a["pat2_id"],
                    "professional_id": clinic_a["prof2_id"],
                    "service_id": clinic_a["svc_id"],
                    "starts_at": s2.isoformat(),
                },
            )
        ).json()["id"]
        a3 = (
            await client.post(
                "/api/v1/appointments",
                headers={"Authorization": f"Bearer {tok_admin}"},
                json={
                    "patient_id": clinic_a["pat1_id"],
                    "professional_id": clinic_a["prof1_id"],
                    "service_id": clinic_a["svc_id"],
                    "starts_at": s3.isoformat(),
                },
            )
        ).json()["id"]

        # 1. Invalid date range & > 366 days -> 422
        r_inv = await client.get(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok_admin}"},
            params={"from": "2027-06-10", "to": "2027-06-09"},
        )
        assert r_inv.status_code == 422
        r_367 = await client.get(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok_admin}"},
            params={"from": "2027-01-01", "to": "2028-01-03"},
        )
        assert r_367.status_code == 422

        # 2. Admin sees all 3 with patient contact & stable pagination
        r_page1 = await client.get(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok_admin}"},
            params={"limit": 2, "offset": 0},
        )
        assert r_page1.status_code == 200
        p1_data = r_page1.json()
        assert p1_data["total"] == 3
        assert [item["id"] for item in p1_data["items"]] == [a1, a2]
        assert p1_data["items"][0]["patient"]["phone_e164"] == "+5511999990001"
        assert p1_data["items"][0]["patient"]["email"] == "pat1@clinica.dev"

        r_page2 = await client.get(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok_admin}"},
            params={"limit": 2, "offset": 2},
        )
        assert [item["id"] for item in r_page2.json()["items"]] == [a3]

        # 3. Combined filters (from/to + patient_id + status)
        r_filt = await client.get(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok_admin}"},
            params={
                "from": "2027-06-07",
                "to": "2027-06-07",
                "patient_id": clinic_a["pat1_id"],
                "status": AppointmentStatus.PENDENTE.value,
            },
        )
        assert r_filt.status_code == 200
        assert [item["id"] for item in r_filt.json()["items"]] == [a1]

        # 4. Receptionist with vs without can_view_patient_contact
        r_rc = await client.get(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok_rc}"},
        )
        assert r_rc.status_code == 200
        assert r_rc.json()["items"][0]["patient"]["phone_e164"] == "+5511999990001"

        r_rnc = await client.get(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok_rnc}"},
        )
        assert r_rnc.status_code == 200
        assert r_rnc.json()["items"][0]["patient"]["phone_e164"] is None
        assert r_rnc.json()["items"][0]["patient"]["email"] is None

        # 5. Professional sees ONLY own (ignores professional_id filter for prof2)
        r_prof_list = await client.get(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok_p1}"},
            params={"professional_id": clinic_a["prof2_id"]},
        )
        assert r_prof_list.status_code == 200
        assert [item["id"] for item in r_prof_list.json()["items"]] == [a1, a3]
        assert r_prof_list.json()["items"][0]["patient"]["phone_e164"] is None

        # Professional detail on colleague's appointment -> 404
        r_prof_other_detail = await client.get(
            f"/api/v1/appointments/{a2}",
            headers={"Authorization": f"Bearer {tok_p1}"},
        )
        assert r_prof_other_detail.status_code == 404

        # Professional detail on own appointment -> 200 with status_history
        r_prof_own_detail = await client.get(
            f"/api/v1/appointments/{a1}",
            headers={"Authorization": f"Bearer {tok_p1}"},
        )
        assert r_prof_own_detail.status_code == 200
        assert len(r_prof_own_detail.json()["status_history"]) == 1

        # 6. Cross-tenant detail -> 404
        r_cross = await client.get(
            f"/api/v1/appointments/{a1}",
            headers={"Authorization": f"Bearer {tok_b}"},
        )
        assert r_cross.status_code == 404

        # 7. Query count (no N+1) on GET /appointments
        queries: list[str] = []
        tenant_engine = get_tenant_engine()

        @event.listens_for(tenant_engine.sync_engine, "before_cursor_execute")
        def _count_queries(
            conn: object,
            cursor: object,
            statement: str,
            parameters: object,
            context: object,
            executemany: bool,
        ) -> None:
            if "appointments" in statement.lower() or "patients" in statement.lower():
                queries.append(statement)

        try:
            r_no_n1 = await client.get(
                "/api/v1/appointments",
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert r_no_n1.status_code == 200
            assert len(queries) <= 2
        finally:
            event.remove(tenant_engine.sync_engine, "before_cursor_execute", _count_queries)

    # 8. app_user without app.clinic_id sees 0 appointments
    async with tenant_sessionmaker() as tenant_session:
        rows = (await tenant_session.execute(select(Appointment))).scalars().all()
        assert len(rows) == 0


async def test_list_appointments_dst_timezone_and_suspended_clinic(
    _ensure_migrated_schema: None,
) -> None:
    seeded = await _seed_read_clinic(timezone_name="America/New_York")
    # 2027-03-14 is US spring-forward DST day (UTC-5 -> UTC-4)
    now_utc = datetime(2027, 3, 14, 10, 0, tzinfo=UTC)
    clock = FixedClock(now_utc)
    dst_slot = local_wall_time_to_utc(date(2027, 3, 14), time(9, 0), "America/New_York")

    app = create_app()
    app.dependency_overrides[get_booking_clock] = lambda: clock
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        tok = await _login(client, seeded["admin_email"], seeded["password"])
        created = await client.post(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "patient_id": seeded["pat1_id"],
                "professional_id": seeded["prof1_id"],
                "service_id": seeded["svc_id"],
                "starts_at": dst_slot.isoformat(),
            },
        )
        assert created.status_code == 201
        appt_id = created.json()["id"]

        r_dst = await client.get(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok}"},
            params={"from": "2027-03-14", "to": "2027-03-14"},
        )
        assert r_dst.status_code == 200
        assert [item["id"] for item in r_dst.json()["items"]] == [appt_id]

        # Suspend clinic and verify both GET /appointments and GET /appointments/{id} return 403
        async with platform_sessionmaker() as session, session.begin():
            await session.execute(
                text("UPDATE clinics SET status = 'suspensa' WHERE id = :cid"),
                {"cid": uuid.UUID(seeded["clinic_id"])},
            )

        r_susp_list = await client.get(
            "/api/v1/appointments",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r_susp_list.status_code == 403
        assert r_susp_list.json()["code"] == "clinic_suspended"

        r_susp_detail = await client.get(
            f"/api/v1/appointments/{appt_id}",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r_susp_detail.status_code == 403
        assert r_susp_detail.json()["code"] == "clinic_suspended"
