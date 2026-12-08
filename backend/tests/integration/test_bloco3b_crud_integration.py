from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.config.settings import get_settings
from app.core.security import hash_password
from app.database.redis import create_redis_client
from app.database.session import dispose_engines, platform_sessionmaker
from app.main import create_app
from app.models import Appointment, Clinic, Patient, Plan, Professional, Service, User

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_INTEGRATION_TESTS") != "1",
        reason="Set RUN_INTEGRATION_TESTS=1 with Docker Postgres/Redis running.",
    ),
]


@pytest.fixture(autouse=True)
async def _clear_rate_limits() -> None:
    redis_url = get_settings().REDIS_URL
    if redis_url is None:
        return
    redis = create_redis_client(redis_url.get_secret_value())
    try:
        keys = [key async for key in redis.scan_iter(match="rl:auth:*")]
        if keys:
            await redis.delete(*keys)
    finally:
        await redis.aclose()


async def _seed_clinic(
    *,
    max_professionals: int | None = 5,
    status: str = "ativa",
) -> dict[str, str]:
    plan_id = uuid.uuid4()
    clinic_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    pw = "SenhaForte#2026"
    admin_email = f"admin-{clinic_id.hex[:8]}@clinica.dev"

    async with platform_sessionmaker() as session, session.begin():
        session.add(
            Plan(
                id=plan_id,
                name=f"plan-{plan_id}",
                price_cents=19900,
                max_professionals=max_professionals,
            )
        )
        await session.flush()
        session.add(
            Clinic(
                id=clinic_id,
                slug=f"c-{clinic_id.hex[:12]}",
                name="Clínica Bloco 3B",
                plan_id=plan_id,
                status=status,
            )
        )
        await session.flush()
        session.add(
            User(
                id=admin_id,
                clinic_id=clinic_id,
                email=admin_email,
                password_hash=hash_password(pw),
                full_name="Admin Clínica",
                role="clinic_admin",
                active=True,
            )
        )
    return {
        "clinic_id": str(clinic_id),
        "admin_id": str(admin_id),
        "admin_email": admin_email,
        "password": pw,
    }


async def _login(ac: AsyncClient, email: str, password: str) -> str:
    resp = await ac.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return str(resp.json()["access_token"])


async def test_clinic_users_catalog_and_audit_logs_crud() -> None:
    clinic = await _seed_clinic()
    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            admin_token = await _login(ac, clinic["admin_email"], clinic["password"])
            admin_h = {"Authorization": f"Bearer {admin_token}"}

            # Clinic GET + PATCH + logo upload
            c_get = await ac.get("/api/v1/clinic", headers=admin_h)
            assert c_get.status_code == 200
            c_patch = await ac.patch(
                "/api/v1/clinic",
                headers=admin_h,
                json={
                    "name": "Clínica Atualizada",
                    "primary_color": "#112233",
                    "slot_step_minutes": 10,
                },
            )
            assert c_patch.status_code == 200
            assert c_patch.json()["name"] == "Clínica Atualizada"
            assert c_patch.json()["primary_color"] == "#112233"

            bad_logo = await ac.post(
                "/api/v1/clinic/logo",
                headers=admin_h,
                files={"file": ("evil.txt", b"not-an-image", "text/plain")},
            )
            assert bad_logo.status_code == 422

            png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
            ok_logo = await ac.post(
                "/api/v1/clinic/logo",
                headers=admin_h,
                files={"file": ("logo.png", png_bytes, "image/png")},
            )
            assert ok_logo.status_code == 200
            assert ok_logo.json()["logo_url"].endswith(".png")

            # Users CRUD
            rec_email = f"rec-{uuid.uuid4().hex[:6]}@clinica.dev"
            rec_pw = "RecepcaoForte#2026"
            u_create = await ac.post(
                "/api/v1/users",
                headers=admin_h,
                json={
                    "email": rec_email,
                    "password": rec_pw,
                    "full_name": "Maria Recepção",
                    "role": "receptionist",
                },
            )
            assert u_create.status_code == 201
            rec_id = u_create.json()["id"]

            # Duplicate email -> 409
            u_dup = await ac.post(
                "/api/v1/users",
                headers=admin_h,
                json={
                    "email": rec_email,
                    "password": rec_pw,
                    "full_name": "Dup",
                    "role": "receptionist",
                },
            )
            assert u_dup.status_code == 409

            # Self-deactivation blocked
            self_del = await ac.delete(f"/api/v1/users/{clinic['admin_id']}", headers=admin_h)
            assert self_del.status_code == 409

            u_list = await ac.get("/api/v1/users?limit=10&offset=0", headers=admin_h)
            assert u_list.status_code == 200
            assert u_list.json()["total"] == 2

            # Catalog CRUD as admin vs read-only receptionist
            rec_token = await _login(ac, rec_email, rec_pw)
            rec_h = {"Authorization": f"Bearer {rec_token}"}

            assert (await ac.get("/api/v1/clinic", headers=rec_h)).status_code == 403

            spec = await ac.post(
                "/api/v1/specialties",
                headers=admin_h,
                json={"name": "Cardiologia"},
            )
            assert spec.status_code == 201
            spec_id = spec.json()["id"]

            assert (
                await ac.post("/api/v1/specialties", headers=rec_h, json={"name": "Neuro"})
            ).status_code == 403
            assert (await ac.get("/api/v1/specialties", headers=rec_h)).status_code == 200

            svc = await ac.post(
                "/api/v1/services",
                headers=admin_h,
                json={
                    "name": "Consulta Cardiológica",
                    "specialty_id": spec_id,
                    "duration_minutes": 30,
                    "buffer_minutes": 10,
                    "price_cents": 25000,
                },
            )
            assert svc.status_code == 201

            room = await ac.post("/api/v1/rooms", headers=admin_h, json={"name": "Sala 1"})
            assert room.status_code == 201

            ins = await ac.post("/api/v1/insurance-plans", headers=admin_h, json={"name": "Unimed"})
            assert ins.status_code == 201

            # Audit logs query
            logs = await ac.get("/api/v1/audit-logs?entity=clinic", headers=admin_h)
            assert logs.status_code == 200
            assert logs.json()["total"] >= 2
            assert (await ac.get("/api/v1/audit-logs", headers=rec_h)).status_code == 403

            # Deactivate receptionist
            assert (await ac.delete(f"/api/v1/users/{rec_id}", headers=admin_h)).status_code == 204
    finally:
        await dispose_engines()


async def test_professionals_plan_limit_working_hours_and_blocks_rbac() -> None:
    clinic = await _seed_clinic(max_professionals=1)
    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            admin_token = await _login(ac, clinic["admin_email"], clinic["password"])
            admin_h = {"Authorization": f"Bearer {admin_token}"}

            # Create professional user + receptionist user
            prof_email = f"prof-{uuid.uuid4().hex[:6]}@clinica.dev"
            prof_pw = "ProfForte#2026"
            u_prof = await ac.post(
                "/api/v1/users",
                headers=admin_h,
                json={
                    "email": prof_email,
                    "password": prof_pw,
                    "full_name": "Dra. Helena",
                    "role": "professional",
                },
            )
            assert u_prof.status_code == 201
            prof_user_id = u_prof.json()["id"]

            rec_email = f"rec-{uuid.uuid4().hex[:6]}@clinica.dev"
            rec_pw = "RecForte#2026"
            await ac.post(
                "/api/v1/users",
                headers=admin_h,
                json={
                    "email": rec_email,
                    "password": rec_pw,
                    "full_name": "Recepção",
                    "role": "receptionist",
                },
            )

            svc = await ac.post(
                "/api/v1/services",
                headers=admin_h,
                json={"name": "Consulta", "duration_minutes": 30, "buffer_minutes": 0},
            )
            svc_id = svc.json()["id"]

            # 1st professional -> 201
            p1 = await ac.post(
                "/api/v1/professionals",
                headers=admin_h,
                json={"display_name": "Dra. Helena", "user_id": prof_user_id},
            )
            assert p1.status_code == 201
            p1_id = p1.json()["id"]

            # 2nd active professional exceeds max_professionals=1 -> 402 plan_limit_reached
            p2 = await ac.post(
                "/api/v1/professionals",
                headers=admin_h,
                json={"display_name": "Dr. Segundo"},
            )
            assert p2.status_code == 402
            assert p2.json()["code"] == "plan_limit_reached"

            # Inactive professional does not hit active limit (can exist for another test)
            p_other = await ac.post(
                "/api/v1/professionals",
                headers=admin_h,
                json={"display_name": "Dr. Inativo", "active": False},
            )
            assert p_other.status_code == 201
            other_id = p_other.json()["id"]

            # Link services + working hours
            link = await ac.put(
                f"/api/v1/professionals/{p1_id}/services",
                headers=admin_h,
                json={"service_ids": [svc_id]},
            )
            assert link.status_code == 200
            assert link.json()["service_ids"] == [svc_id]

            wh = await ac.put(
                f"/api/v1/professionals/{p1_id}/working-hours",
                headers=admin_h,
                json={"items": [{"weekday": 1, "start_time": "08:00:00", "end_time": "12:00:00"}]},
            )
            assert wh.status_code == 200
            assert len(wh.json()) == 1

            # Professional can read own working hours & create own block, but NOT other's
            prof_token = await _login(ac, prof_email, prof_pw)
            prof_h = {"Authorization": f"Bearer {prof_token}"}
            wh_own = await ac.get(f"/api/v1/professionals/{p1_id}/working-hours", headers=prof_h)
            assert wh_own.status_code == 200
            wh_other = await ac.get(
                f"/api/v1/professionals/{other_id}/working-hours",
                headers=prof_h,
            )
            assert wh_other.status_code == 403

            t0 = datetime.now(UTC) + timedelta(days=1)
            own_block = await ac.post(
                f"/api/v1/professionals/{p1_id}/blocks",
                headers=prof_h,
                json={
                    "starts_at": t0.isoformat(),
                    "ends_at": (t0 + timedelta(hours=2)).isoformat(),
                    "reason": "Congresso",
                },
            )
            assert own_block.status_code == 201
            other_block = await ac.post(
                f"/api/v1/professionals/{other_id}/blocks",
                headers=prof_h,
                json={
                    "starts_at": t0.isoformat(),
                    "ends_at": (t0 + timedelta(hours=2)).isoformat(),
                },
            )
            assert other_block.status_code == 403

            # Receptionist can create & delete blocks for any professional
            rec_token = await _login(ac, rec_email, rec_pw)
            rec_h = {"Authorization": f"Bearer {rec_token}"}
            rec_block = await ac.post(
                f"/api/v1/professionals/{other_id}/blocks",
                headers=rec_h,
                json={
                    "starts_at": t0.isoformat(),
                    "ends_at": (t0 + timedelta(hours=1)).isoformat(),
                },
            )
            assert rec_block.status_code == 201
            del_block = await ac.delete(
                f"/api/v1/professionals/{other_id}/blocks/{rec_block.json()['id']}",
                headers=rec_h,
            )
            assert del_block.status_code == 204
    finally:
        await dispose_engines()


async def test_patients_encryption_scoping_lgpd_and_rls_isolation() -> None:
    clinic_a = await _seed_clinic()
    clinic_b = await _seed_clinic()

    # Seed a professional + service + two patients (one with appointment, one without) in clinic A
    prof_id = uuid.uuid4()
    prof_user_id = uuid.uuid4()
    prof_email = f"prof-{uuid.uuid4().hex[:6]}@clinica.dev"
    prof_pw = "ProfForte#2026"
    svc_id = uuid.uuid4()
    pat_other_id = uuid.uuid4()

    async with platform_sessionmaker() as session, session.begin():
        cid = uuid.UUID(clinic_a["clinic_id"])
        session.add(
            User(
                id=prof_user_id,
                clinic_id=cid,
                email=prof_email,
                password_hash=hash_password(prof_pw),
                full_name="Dr. Escopo",
                role="professional",
                active=True,
            )
        )
        await session.flush()
        session.add(
            Professional(
                id=prof_id,
                clinic_id=cid,
                user_id=prof_user_id,
                display_name="Dr. Escopo",
                active=True,
            )
        )
        session.add(
            Service(id=svc_id, clinic_id=cid, name="Retorno", duration_minutes=20, buffer_minutes=0)
        )
        session.add(
            Patient(
                id=pat_other_id,
                clinic_id=cid,
                full_name="Paciente Sem Vínculo",
                phone_e164="+5511988887777",
            )
        )

    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            tok_a = await _login(ac, clinic_a["admin_email"], clinic_a["password"])
            tok_b = await _login(ac, clinic_b["admin_email"], clinic_b["password"])
            admin_a_h = {"Authorization": f"Bearer {tok_a}"}
            admin_b_h = {"Authorization": f"Bearer {tok_b}"}

            # Create receptionist without can_view_patient_contact
            rec_email = f"rec-nocontact-{uuid.uuid4().hex[:6]}@clinica.dev"
            rec_pw = "RecForte#2026"
            await ac.post(
                "/api/v1/users",
                headers=admin_a_h,
                json={
                    "email": rec_email,
                    "password": rec_pw,
                    "full_name": "Recepção Restrita",
                    "role": "receptionist",
                    "permissions": {"can_view_patient_contact": False},
                },
            )
            rec_h = {"Authorization": f"Bearer {await _login(ac, rec_email, rec_pw)}"}

            # Create patient with encrypted birth_date & notes
            created = await ac.post(
                "/api/v1/patients",
                headers=admin_a_h,
                json={
                    "full_name": "Ana Clara",
                    "phone_e164": "+5511999991111",
                    "email": "ana@exemplo.dev",
                    "birth_date": "1992-05-10",
                    "notes": "Alergia a dipirona",
                },
            )
            assert created.status_code == 201
            pat_id = created.json()["id"]
            assert created.json()["notes"] == "Alergia a dipirona"
            assert created.json()["birth_date"] == "1992-05-10"

            # Raw DB columns must be encrypted (not plaintext)
            async with platform_sessionmaker() as session:
                raw = (
                    await session.execute(
                        text("SELECT birth_date_enc, notes_enc FROM patients WHERE id = :pid"),
                        {"pid": uuid.UUID(pat_id)},
                    )
                ).one()
                assert b"1992-05-10" not in bytes(raw.birth_date_enc)
                assert b"Alergia" not in bytes(raw.notes_enc)

            # Restricted receptionist sees masked contact
            masked = await ac.get(f"/api/v1/patients/{pat_id}", headers=rec_h)
            assert masked.status_code == 200
            assert masked.json()["phone_e164"] is None
            assert masked.json()["email"] is None

            # Link an appointment for Ana Clara with Dr. Escopo
            starts = datetime.now(UTC) + timedelta(days=2)
            async with platform_sessionmaker() as session, session.begin():
                session.add(
                    Appointment(
                        clinic_id=uuid.UUID(clinic_a["clinic_id"]),
                        patient_id=uuid.UUID(pat_id),
                        professional_id=prof_id,
                        service_id=svc_id,
                        starts_at=starts,
                        ends_at=starts + timedelta(minutes=20),
                        occupied_until=starts + timedelta(minutes=20),
                        status="confirmado",
                        source="staff",
                    )
                )

            prof_h = {"Authorization": f"Bearer {await _login(ac, prof_email, prof_pw)}"}
            prof_list = await ac.get("/api/v1/patients", headers=prof_h)
            assert prof_list.status_code == 200
            assert [p["id"] for p in prof_list.json()["items"]] == [pat_id]
            assert (
                await ac.get(f"/api/v1/patients/{pat_other_id}", headers=prof_h)
            ).status_code == 403
            pat_appts = await ac.get(f"/api/v1/patients/{pat_id}/appointments", headers=prof_h)
            assert pat_appts.json()["total"] == 1

            # Cross-tenant isolation: Clinic B cannot see Clinic A's patient
            cross_pat = await ac.get(f"/api/v1/patients/{pat_id}", headers=admin_b_h)
            assert cross_pat.status_code == 404

            # Suspend Clinic A -> normal patient creation blocked (403), LGPD export still allowed!
            async with platform_sessionmaker() as session, session.begin():
                await session.execute(
                    text("UPDATE clinics SET status = 'suspensa' WHERE id = :cid"),
                    {"cid": uuid.UUID(clinic_a["clinic_id"])},
                )
            assert (
                await ac.post(
                    "/api/v1/patients",
                    headers=admin_a_h,
                    json={"full_name": "Blocked", "phone_e164": "+5511977776666"},
                )
            ).status_code == 403

            exported = await ac.get(f"/api/v1/patients/{pat_id}/export", headers=admin_a_h)
            assert exported.status_code == 200
            assert exported.json()["patient"]["full_name"] == "Ana Clara"
            assert len(exported.json()["appointments"]) == 1

            # Reactivate and anonymize
            async with platform_sessionmaker() as session, session.begin():
                await session.execute(
                    text("UPDATE clinics SET status = 'ativa' WHERE id = :cid"),
                    {"cid": uuid.UUID(clinic_a["clinic_id"])},
                )
            anon = await ac.post(f"/api/v1/patients/{pat_id}/anonymize", headers=admin_a_h)
            assert anon.status_code == 200
            assert anon.json()["full_name"] == "Paciente Anonimizado"
            assert anon.json()["email"] is None
            assert anon.json()["birth_date"] is None
            assert anon.json()["notes"] is None
            assert anon.json()["anonymized_at"] is not None

            # Updating anonymized patient -> 409
            assert (
                await ac.patch(
                    f"/api/v1/patients/{pat_id}",
                    headers=admin_a_h,
                    json={"full_name": "Tentativa"},
                )
            ).status_code == 409
    finally:
        await dispose_engines()
