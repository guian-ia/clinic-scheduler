from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.errors import EXCLUSION_VIOLATION, INSUFFICIENT_PRIVILEGE, extract_pg_sqlstate
from app.database.session import (
    dispose_engines,
    platform_sessionmaker,
    tenant_sessionmaker,
)
from app.models import Clinic, Patient, Plan, Professional, Room, Service, User

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_INTEGRATION_TESTS") != "1",
        reason="Set RUN_INTEGRATION_TESTS=1 with Docker Postgres/Redis running.",
    ),
]


async def test_pg_roles_and_exclusion_constraints_exist() -> None:
    try:
        async with platform_sessionmaker() as session:
            roles_res = await session.execute(
                text(
                    "SELECT rolname, rolsuper, rolbypassrls "
                    "FROM pg_roles WHERE rolname IN ('app_user', 'app_platform', 'clinic_resolver') "
                    "ORDER BY rolname"
                )
            )
            roles = {row.rolname: (row.rolsuper, row.rolbypassrls) for row in roles_res}
            assert roles["app_platform"] == (False, True)
            assert roles["app_user"] == (False, False)
            assert roles["clinic_resolver"] == (False, True)

            constraints_res = await session.execute(
                text(
                    "SELECT conname, contype FROM pg_constraint "
                    "WHERE conrelid = 'appointments'::regclass AND contype = 'x' "
                    "ORDER BY conname"
                )
            )
            names = [row.conname for row in constraints_res]
            assert names == ["no_overlap_professional", "no_overlap_room"]
    finally:
        await dispose_engines()


async def test_resolve_clinic_slug_with_non_superuser_owner() -> None:
    clinic_id = uuid.uuid4()
    plan_id = uuid.uuid4()
    slug = f"slug-ns-{str(clinic_id)[:8]}"

    try:
        async with platform_sessionmaker() as session, session.begin():
            session.add(Plan(id=plan_id, name=f"plan-{plan_id}", price_cents=9900))
            await session.flush()
            session.add(Clinic(id=clinic_id, slug=slug, name="Clínica Resolver", plan_id=plan_id))

            owner_row = (
                await session.execute(
                    text(
                        "SELECT r.rolname, r.rolsuper, r.rolbypassrls "
                        "FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner "
                        "WHERE p.proname = 'resolve_clinic_slug'"
                    )
                )
            ).one()
            assert owner_row.rolname == "clinic_resolver"
            assert owner_row.rolsuper is False
            assert owner_row.rolbypassrls is True

        # Execute as app_user without setting app.clinic_id GUC
        async with tenant_sessionmaker() as session, session.begin():
            resolved = (
                await session.execute(
                    text("SELECT id, slug, status FROM resolve_clinic_slug(:slug)"),
                    {"slug": slug},
                )
            ).one()
            assert resolved.id == clinic_id
            assert resolved.status == "trial"
    finally:
        await dispose_engines()


async def test_rls_isolation_encryption_immutability_and_exclusion() -> None:
    clinic_a_id = uuid.uuid4()
    clinic_b_id = uuid.uuid4()
    plan_id = uuid.uuid4()
    user_a_id = uuid.uuid4()
    user_a2_id = uuid.uuid4()
    user_b_id = uuid.uuid4()
    prof_a_id = uuid.uuid4()
    prof_a2_id = uuid.uuid4()
    prof_b_id = uuid.uuid4()
    service_a_id = uuid.uuid4()
    service_b_id = uuid.uuid4()
    room_a_id = uuid.uuid4()
    patient_a_id = uuid.uuid4()
    patient_b_id = uuid.uuid4()
    appt_b_id = uuid.uuid4()

    try:
        async with platform_sessionmaker() as session, session.begin():
            plan = Plan(id=plan_id, name=f"plan-{plan_id}", price_cents=9900)
            session.add(plan)
            await session.flush()

            clinic_a = Clinic(
                id=clinic_a_id,
                slug=f"clinica-a-{str(clinic_a_id)[:8]}",
                name="Clínica A",
                plan_id=plan_id,
            )
            clinic_b = Clinic(
                id=clinic_b_id,
                slug=f"clinica-b-{str(clinic_b_id)[:8]}",
                name="Clínica B",
                plan_id=plan_id,
            )
            session.add_all([clinic_a, clinic_b])
            await session.flush()

            user_a = User(
                id=user_a_id,
                clinic_id=clinic_a_id,
                email=f"prof-{user_a_id}@exemplo.dev",
                password_hash="argon2id-test-hash",
                full_name="Dra. Teste",
                role="professional",
            )
            user_a2 = User(
                id=user_a2_id,
                clinic_id=clinic_a_id,
                email=f"prof2-{user_a2_id}@exemplo.dev",
                password_hash="argon2id-test-hash",
                full_name="Dr. Teste 2",
                role="professional",
            )
            user_b = User(
                id=user_b_id,
                clinic_id=clinic_b_id,
                email=f"profb-{user_b_id}@exemplo.dev",
                password_hash="argon2id-test-hash",
                full_name="Dr. Clínica B",
                role="professional",
            )
            session.add_all([user_a, user_a2, user_b])
            await session.flush()

            prof_a = Professional(
                id=prof_a_id,
                clinic_id=clinic_a_id,
                user_id=user_a_id,
                display_name="Dra. Teste",
            )
            prof_a2 = Professional(
                id=prof_a2_id,
                clinic_id=clinic_a_id,
                user_id=user_a2_id,
                display_name="Dr. Teste 2",
            )
            prof_b = Professional(
                id=prof_b_id,
                clinic_id=clinic_b_id,
                user_id=user_b_id,
                display_name="Dr. Clínica B",
            )
            service_a = Service(
                id=service_a_id,
                clinic_id=clinic_a_id,
                name="Consulta",
                duration_minutes=30,
                buffer_minutes=10,
            )
            service_b = Service(
                id=service_b_id,
                clinic_id=clinic_b_id,
                name="Consulta B",
                duration_minutes=30,
                buffer_minutes=0,
            )
            room_a = Room(id=room_a_id, clinic_id=clinic_a_id, name="Sala 1")
            patient_a = Patient(
                id=patient_a_id,
                clinic_id=clinic_a_id,
                full_name="Paciente A",
                phone_e164="+5511999990101",
                birth_date_enc="1992-03-10",
                notes_enc="Observação confidencial A",
            )
            patient_b = Patient(
                id=patient_b_id,
                clinic_id=clinic_b_id,
                full_name="Paciente B",
                phone_e164="+5511999990102",
            )
            session.add_all(
                [prof_a, prof_a2, prof_b, service_a, service_b, room_a, patient_a, patient_b]
            )
            await session.flush()

            b_start = datetime.now(UTC) + timedelta(days=2)
            await session.execute(
                text(
                    "INSERT INTO appointments "
                    "(id, clinic_id, patient_id, professional_id, service_id, "
                    "starts_at, ends_at, occupied_until) "
                    "VALUES (:id, :cid, :pid, :prof, :srv, :s, :e, :o)"
                ),
                {
                    "id": appt_b_id,
                    "cid": str(clinic_b_id),
                    "pid": str(patient_b_id),
                    "prof": str(prof_b_id),
                    "srv": str(service_b_id),
                    "s": b_start,
                    "e": b_start + timedelta(minutes=30),
                    "o": b_start + timedelta(minutes=30),
                },
            )

        # Verify raw bytea is encrypted
        async with platform_sessionmaker() as session:
            raw_row = (
                await session.execute(
                    text("SELECT birth_date_enc, notes_enc FROM patients WHERE id = :pid"),
                    {"pid": patient_a_id},
                )
            ).one()
            assert b"1992-03-10" not in bytes(raw_row.birth_date_enc)
            assert b"confidencial" not in bytes(raw_row.notes_enc)

        # (a) RLS under app_user: SELECT without app.clinic_id returns 0 rows
        async with tenant_sessionmaker() as session, session.begin():
            assert (
                await session.execute(text("SELECT count(*) FROM patients"))
            ).scalar_one() == 0
            assert (
                await session.execute(text("SELECT count(*) FROM appointments"))
            ).scalar_one() == 0

        # (b) & (c) With clinic A GUC: sees only A (never B), cannot INSERT for B
        async with tenant_sessionmaker() as session, session.begin():
            await session.execute(
                text("SELECT set_config('app.clinic_id', :cid, true)"),
                {"cid": str(clinic_a_id)},
            )
            patient_rows = (await session.execute(text("SELECT id FROM patients"))).scalars().all()
            assert patient_rows == [patient_a_id]
            assert patient_b_id not in patient_rows

            appt_rows = (
                await session.execute(text("SELECT id FROM appointments"))
            ).scalars().all()
            assert appt_b_id not in appt_rows

            with pytest.raises(DBAPIError) as exc_info:
                await session.execute(
                    text(
                        "INSERT INTO patients (clinic_id, full_name, phone_e164) "
                        "VALUES (:cid, 'Invasor', '+5511999990199')"
                    ),
                    {"cid": str(clinic_b_id)},
                )
            assert extract_pg_sqlstate(exc_info.value) == INSUFFICIENT_PRIVILEGE

        # (e) Overlap exclusion constraints for professional AND room (SQLSTATE 23P01)
        start = datetime.now(UTC) + timedelta(days=1)
        end = start + timedelta(minutes=30)
        occupied = end + timedelta(minutes=10)
        async with tenant_sessionmaker() as session, session.begin():
            await session.execute(
                text("SELECT set_config('app.clinic_id', :cid, true)"),
                {"cid": str(clinic_a_id)},
            )
            await session.execute(
                text(
                    "INSERT INTO appointments "
                    "(clinic_id, patient_id, professional_id, service_id, room_id, "
                    "starts_at, ends_at, occupied_until) "
                    "VALUES (:cid, :pid, :prof, :srv, :room, :s, :e, :o)"
                ),
                {
                    "cid": str(clinic_a_id),
                    "pid": str(patient_a_id),
                    "prof": str(prof_a_id),
                    "srv": str(service_a_id),
                    "room": str(room_a_id),
                    "s": start,
                    "e": end,
                    "o": occupied,
                },
            )

            # Same professional overlapping (within buffer) -> 23P01
            with pytest.raises(IntegrityError) as prof_overlap_exc:
                async with session.begin_nested():
                    await session.execute(
                        text(
                            "INSERT INTO appointments "
                            "(clinic_id, patient_id, professional_id, service_id, "
                            "starts_at, ends_at, occupied_until) "
                            "VALUES (:cid, :pid, :prof, :srv, :s, :e, :o)"
                        ),
                        {
                            "cid": str(clinic_a_id),
                            "pid": str(patient_a_id),
                            "prof": str(prof_a_id),
                            "srv": str(service_a_id),
                            "s": end + timedelta(minutes=5),
                            "e": end + timedelta(minutes=35),
                            "o": end + timedelta(minutes=45),
                        },
                    )
            assert extract_pg_sqlstate(prof_overlap_exc.value) == EXCLUSION_VIOLATION

            # Different professional in same room overlapping -> 23P01
            with pytest.raises(IntegrityError) as room_overlap_exc:
                async with session.begin_nested():
                    await session.execute(
                        text(
                            "INSERT INTO appointments "
                            "(clinic_id, patient_id, professional_id, service_id, room_id, "
                            "starts_at, ends_at, occupied_until) "
                            "VALUES (:cid, :pid, :prof, :srv, :room, :s, :e, :o)"
                        ),
                        {
                            "cid": str(clinic_a_id),
                            "pid": str(patient_a_id),
                            "prof": str(prof_a2_id),
                            "srv": str(service_a_id),
                            "room": str(room_a_id),
                            "s": start + timedelta(minutes=10),
                            "e": end + timedelta(minutes=10),
                            "o": occupied + timedelta(minutes=10),
                        },
                    )
            assert extract_pg_sqlstate(room_overlap_exc.value) == EXCLUSION_VIOLATION

        # (d) audit_logs immutability trigger: both UPDATE and DELETE fail
        async with platform_sessionmaker() as session, session.begin():
            inserted_id = (
                await session.execute(
                    text(
                        "INSERT INTO audit_logs (clinic_id, actor_type, action, entity) "
                        "VALUES (:cid, 'system', 'test.event', 'clinic') RETURNING id"
                    ),
                    {"cid": str(clinic_a_id)},
                )
            ).scalar_one()

            with pytest.raises(DBAPIError):
                async with session.begin_nested():
                    await session.execute(
                        text("UPDATE audit_logs SET action = 'tampered' WHERE id = :id"),
                        {"id": inserted_id},
                    )

            with pytest.raises(DBAPIError):
                async with session.begin_nested():
                    await session.execute(
                        text("DELETE FROM audit_logs WHERE id = :id"),
                        {"id": inserted_id},
                    )
    finally:
        await dispose_engines()
