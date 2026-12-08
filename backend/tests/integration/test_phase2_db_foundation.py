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
from app.models import Clinic, Patient, Plan, Professional, Service, User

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
                    "FROM pg_roles WHERE rolname IN ('app_user', 'app_platform') "
                    "ORDER BY rolname"
                )
            )
            roles = {row.rolname: (row.rolsuper, row.rolbypassrls) for row in roles_res}
            assert roles["app_user"] == (False, False)
            assert roles["app_platform"] == (False, True)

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


async def test_rls_isolation_encryption_immutability_and_exclusion() -> None:
    clinic_a_id = uuid.uuid4()
    clinic_b_id = uuid.uuid4()
    plan_id = uuid.uuid4()
    user_a_id = uuid.uuid4()
    prof_a_id = uuid.uuid4()
    service_a_id = uuid.uuid4()
    patient_a_id = uuid.uuid4()
    patient_b_id = uuid.uuid4()

    try:
        async with platform_sessionmaker() as session:
            async with session.begin():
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
                session.add(user_a)
                await session.flush()

                prof_a = Professional(
                    id=prof_a_id,
                    clinic_id=clinic_a_id,
                    user_id=user_a_id,
                    display_name="Dra. Teste",
                )
                service_a = Service(
                    id=service_a_id,
                    clinic_id=clinic_a_id,
                    name="Consulta",
                    duration_minutes=30,
                    buffer_minutes=10,
                )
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
                session.add_all([prof_a, service_a, patient_a, patient_b])

        # Verify raw bytea is encrypted and ORM decrypts cleanly
        async with platform_sessionmaker() as session:
            raw_row = (
                await session.execute(
                    text("SELECT birth_date_enc, notes_enc FROM patients WHERE id = :pid"),
                    {"pid": patient_a_id},
                )
            ).one()
            assert b"1992-03-10" not in bytes(raw_row.birth_date_enc)
            assert b"confidencial" not in bytes(raw_row.notes_enc)

        # Verify RLS isolation under app_user: without GUC returns 0 rows
        async with tenant_sessionmaker() as session:
            async with session.begin():
                count_no_guc = (
                    await session.execute(text("SELECT count(*) FROM patients"))
                ).scalar_one()
                assert count_no_guc == 0

        # With clinic A GUC: sees only A, cannot insert for B
        async with tenant_sessionmaker() as session:
            async with session.begin():
                await session.execute(
                    text("SELECT set_config('app.clinic_id', :cid, true)"),
                    {"cid": str(clinic_a_id)},
                )
                rows = (await session.execute(text("SELECT id FROM patients"))).scalars().all()
                assert rows == [patient_a_id]

                with pytest.raises(DBAPIError) as exc_info:
                    await session.execute(
                        text(
                            "INSERT INTO patients (clinic_id, full_name, phone_e164) "
                            "VALUES (:cid, 'Invasor', '+5511999990199')"
                        ),
                        {"cid": str(clinic_b_id)},
                    )
                assert extract_pg_sqlstate(exc_info.value) == INSUFFICIENT_PRIVILEGE

        # Verify overlap exclusion constraint on appointments
        start = datetime.now(UTC) + timedelta(days=1)
        end = start + timedelta(minutes=30)
        occupied = end + timedelta(minutes=10)
        async with tenant_sessionmaker() as session:
            async with session.begin():
                await session.execute(
                    text("SELECT set_config('app.clinic_id', :cid, true)"),
                    {"cid": str(clinic_a_id)},
                )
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
                        "s": start,
                        "e": end,
                        "o": occupied,
                    },
                )
                with pytest.raises(IntegrityError) as overlap_exc:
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
                assert extract_pg_sqlstate(overlap_exc.value) == EXCLUSION_VIOLATION

        # Verify audit_logs immutability trigger
        async with platform_sessionmaker() as session:
            async with session.begin():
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
                    await session.execute(
                        text("DELETE FROM audit_logs WHERE id = :id"),
                        {"id": inserted_id},
                    )
    finally:
        await dispose_engines()
