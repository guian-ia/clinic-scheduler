from __future__ import annotations

import os
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.appointments import SLOT_RELEASING_STATUSES
from app.database.session import dispose_engines, platform_sessionmaker, tenant_sessionmaker
from app.models import Appointment, Clinic, Patient, Plan, Professional, Service
from app.repositories.availability import AvailabilityRepository

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_INTEGRATION_TESTS") != "1",
        reason="Set RUN_INTEGRATION_TESTS=1 with Docker Postgres/Redis running.",
    ),
]


@pytest.fixture(autouse=True)
async def _cleanup() -> AsyncGenerator[None, None]:
    try:
        yield
    finally:
        await dispose_engines()


async def test_db_check_constraint_enforces_max_24h_occupied_span() -> None:
    plan_id = uuid.uuid4()
    cid = uuid.uuid4()
    pid = uuid.uuid4()
    sid = uuid.uuid4()
    pat_id = uuid.uuid4()

    async with platform_sessionmaker() as s, s.begin():
        s.add(Plan(id=plan_id, name=f"plan-span-{plan_id}", price_cents=19900))
        await s.flush()
        s.add(Clinic(id=cid, slug=f"sp-{cid.hex[:10]}", name="Span", plan_id=plan_id))
        await s.flush()
        s.add(Professional(id=pid, clinic_id=cid, display_name="Dr. Span"))
        s.add(Service(id=sid, clinic_id=cid, name="Svc", duration_minutes=30, buffer_minutes=0))
        s.add(
            Patient(id=pat_id, clinic_id=cid, full_name="Pat Span", phone_e164="+5511999990011")
        )
        await s.flush()

        base = datetime(2027, 6, 10, 8, 0, tzinfo=UTC)
        # Exactly 24 hours -> accepted
        s.add(
            Appointment(
                clinic_id=cid,
                patient_id=pat_id,
                professional_id=pid,
                service_id=sid,
                starts_at=base,
                ends_at=base + timedelta(hours=24),
                occupied_until=base + timedelta(hours=24),
                status="confirmado",
                source="staff",
            )
        )
        await s.flush()

        # > 24 hours -> rejected by ck_appointments_max_span_24h
        s.add(
            Appointment(
                clinic_id=cid,
                patient_id=pat_id,
                professional_id=pid,
                service_id=sid,
                starts_at=base + timedelta(days=5),
                ends_at=base + timedelta(days=6),
                occupied_until=base + timedelta(days=6, minutes=1),
                status="confirmado",
                source="staff",
            )
        )
        with pytest.raises(IntegrityError, match="ck_appointments_max_span_24h"):
            await s.flush()
        await s.rollback()


async def test_bounded_availability_query_equivalence_all_13_cases() -> None:
    """Prove exact equivalence between unbounded baseline query and 24h-bounded query."""
    plan_id = uuid.uuid4()
    c1, c2 = uuid.uuid4(), uuid.uuid4()
    p1, p1_24h, p2, p_c2 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    s1, s2 = uuid.uuid4(), uuid.uuid4()
    pat1, pat2 = uuid.uuid4(), uuid.uuid4()

    ws = datetime(2027, 6, 10, 0, 0, tzinfo=UTC)
    we = datetime(2027, 6, 11, 0, 0, tzinfo=UTC)

    async with platform_sessionmaker() as s, s.begin():
        s.add(Plan(id=plan_id, name=f"plan-eq-{plan_id}", price_cents=19900))
        await s.flush()
        s.add_all(
            [
                Clinic(id=c1, slug=f"eq1-{c1.hex[:8]}", name="Eq1", plan_id=plan_id),
                Clinic(id=c2, slug=f"eq2-{c2.hex[:8]}", name="Eq2", plan_id=plan_id),
            ]
        )
        await s.flush()
        s.add_all(
            [
                Professional(id=p1, clinic_id=c1, display_name="P1"),
                Professional(id=p1_24h, clinic_id=c1, display_name="P1-24h"),
                Professional(id=p2, clinic_id=c1, display_name="P2"),
                Professional(id=p_c2, clinic_id=c2, display_name="PC2"),
                Service(id=s1, clinic_id=c1, name="S1", duration_minutes=30, buffer_minutes=0),
                Service(id=s2, clinic_id=c2, name="S2", duration_minutes=30, buffer_minutes=0),
                Patient(id=pat1, clinic_id=c1, full_name="Pat1", phone_e164="+5511999990012"),
                Patient(id=pat2, clinic_id=c2, full_name="Pat2", phone_e164="+5511999990013"),
            ]
        )
        await s.flush()

        cases: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, datetime, datetime, str]] = [
            # p1: 1. Boundary starts_at == ws - 24h, occupied_until == ws (MUST NOT be returned)
            (c1, pat1, p1, s1, ws - timedelta(hours=24), ws, "confirmado"),
            # p1: 2. Starts at ws (MUST be returned)
            (c1, pat1, p1, s1, ws, ws + timedelta(hours=1), "confirmado"),
            # p1: 3. Inside window, active statuses
            (c1, pat1, p1, s1, ws + timedelta(hours=12), ws + timedelta(hours=13), "pendente"),
            (
                c1,
                pat1,
                p1,
                s1,
                ws + timedelta(hours=13),
                ws + timedelta(hours=14),
                "aguardando_atendimento",
            ),
            (
                c1,
                pat1,
                p1,
                s1,
                ws + timedelta(hours=14),
                ws + timedelta(hours=15),
                "em_atendimento",
            ),
            # p1: 4. Cancelled & nao_compareceu inside window (MUST NOT be returned)
            (c1, pat1, p1, s1, ws + timedelta(hours=15), ws + timedelta(hours=16), "cancelado"),
            (
                c1,
                pat1,
                p1,
                s1,
                ws + timedelta(hours=15),
                ws + timedelta(hours=16),
                "nao_compareceu",
            ),
            # p1: 5. Ends after we (MUST be returned)
            (c1, pat1, p1, s1, we - timedelta(minutes=30), we + timedelta(minutes=30), "concluido"),
            # p1_24h: 6. Totally before window + 24h span crossing ws (ONLY 24h span returned)
            (c1, pat1, p1_24h, s1, ws - timedelta(hours=30), ws - timedelta(hours=29), "concluido"),
            (
                c1,
                pat1,
                p1_24h,
                s1,
                ws - timedelta(hours=12),
                ws + timedelta(hours=12),
                "confirmado",
            ),
            # p2: 7. Different professional in same clinic (MUST NOT be returned for p1)
            (c1, pat1, p2, s1, ws + timedelta(hours=2), ws + timedelta(hours=3), "confirmado"),
            # p_c2: 8. Different clinic under RLS (MUST NOT be returned for c1)
            (c2, pat2, p_c2, s2, ws + timedelta(hours=2), ws + timedelta(hours=3), "confirmado"),
        ]
        for cid, pat, prof, svc, st, occ, status_val in cases:
            s.add(
                Appointment(
                    clinic_id=cid,
                    patient_id=pat,
                    professional_id=prof,
                    service_id=svc,
                    starts_at=st,
                    ends_at=occ,
                    occupied_until=occ,
                    status=status_val,
                    source="staff",
                )
            )

    async with tenant_sessionmaker() as ts, ts.begin():
        await ts.execute(text("SELECT set_config('app.clinic_id', :cid, true)"), {"cid": str(c1)})

        inactive_statuses = tuple(st.value for st in SLOT_RELEASING_STATUSES)
        for target_prof, expected_len in [(p1, 5), (p1_24h, 1)]:
            unbounded_stmt = (
                select(Appointment.starts_at, Appointment.occupied_until)
                .where(
                    Appointment.clinic_id == c1,
                    Appointment.professional_id == target_prof,
                    Appointment.status.notin_(inactive_statuses),
                    Appointment.occupied_until > ws,
                    Appointment.starts_at < we,
                )
                .order_by(Appointment.starts_at.asc())
            )
            expected = [(r[0], r[1]) for r in (await ts.execute(unbounded_stmt)).all()]
            actual = await AvailabilityRepository(ts).list_active_appointment_intervals(
                clinic_id=c1,
                professional_id=target_prof,
                window_start_utc=ws,
                window_end_utc=we,
            )
            assert actual == expected
            assert len(actual) == expected_len
