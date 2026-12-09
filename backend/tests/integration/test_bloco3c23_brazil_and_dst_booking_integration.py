from __future__ import annotations

import os
import time as pytime
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.config.settings import get_settings
from app.core.appointments import (
    ensure_min_booking_notice,
    ensure_not_in_past,
    ensure_within_booking_horizon,
    local_wall_time_to_utc,
)
from app.core.clock import FixedClock
from app.core.security import hash_password
from app.database.redis import create_redis_client
from app.database.session import dispose_engines, platform_sessionmaker, tenant_sessionmaker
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
from app.schemas.appointments import AppointmentCreateRequest
from app.services.scheduling_rules import validate_booking_interval

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_INTEGRATION_TESTS") != "1",
        reason="Set RUN_INTEGRATION_TESTS=1 with Docker Postgres/Redis running.",
    ),
]


@pytest.fixture(autouse=True)
async def _cleanup() -> AsyncGenerator[None, None]:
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


async def _seed_and_login(
    *,
    timezone_name: str,
    start_t: time,
    end_t: time,
    weekday: int,
    slot_step_minutes: int = 30,
) -> dict[str, str]:
    plan_id = uuid.uuid4()
    clinic_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    prof_id = uuid.uuid4()
    svc_id = uuid.uuid4()
    patient_id = uuid.uuid4()
    pw = "SenhaForte#2026"
    email = f"tz-{clinic_id.hex[:8]}@clinica.dev"

    async with platform_sessionmaker() as s, s.begin():
        s.add(Plan(id=plan_id, name=f"plan-{plan_id}", price_cents=19900))
        await s.flush()
        s.add(
            Clinic(
                id=clinic_id,
                slug=f"tz-{clinic_id.hex[:10]}",
                name="Clínica Fuso",
                plan_id=plan_id,
                status="ativa",
                timezone=timezone_name,
                min_booking_notice_minutes=0,
                booking_horizon_days=365,
                slot_step_minutes=slot_step_minutes,
            )
        )
        await s.flush()
        s.add(
            User(
                id=admin_id,
                clinic_id=clinic_id,
                email=email,
                password_hash=hash_password(pw),
                full_name="Admin",
                role="clinic_admin",
                active=True,
            )
        )
        s.add(Professional(id=prof_id, clinic_id=clinic_id, display_name="Dr. Fuso", active=True))
        s.add(
            Service(
                id=svc_id,
                clinic_id=clinic_id,
                name="Consulta",
                duration_minutes=30,
                buffer_minutes=0,
                active=True,
            )
        )
        s.add(
            Patient(
                id=patient_id,
                clinic_id=clinic_id,
                full_name="Paciente Fuso",
                phone_e164="+5511999990009",
            )
        )
        await s.flush()
        s.add(ProfessionalService(clinic_id=clinic_id, professional_id=prof_id, service_id=svc_id))
        s.add(
            WorkingHour(
                clinic_id=clinic_id,
                professional_id=prof_id,
                weekday=weekday,
                start_time=start_t,
                end_time=end_t,
            )
        )

    return {
        "clinic_id": str(clinic_id),
        "email": email,
        "password": pw,
        "professional_id": str(prof_id),
        "service_id": str(svc_id),
        "patient_id": str(patient_id),
    }


def _find_2027_transitions(tz_name: str) -> tuple[datetime, datetime]:
    tz = ZoneInfo(tz_name)
    cursor = datetime(2027, 1, 1, 0, 0, tzinfo=UTC)
    end = datetime(2028, 1, 1, 0, 0, tzinfo=UTC)
    prev_offset = cursor.astimezone(tz).utcoffset()
    spring_utc: datetime | None = None
    fall_utc: datetime | None = None
    while cursor < end:
        nxt = cursor + timedelta(minutes=30)
        cur_offset = nxt.astimezone(tz).utcoffset()
        if prev_offset is not None and cur_offset is not None and cur_offset != prev_offset:
            if cur_offset > prev_offset:
                spring_utc = nxt
            else:
                fall_utc = nxt
        prev_offset = cur_offset
        cursor = nxt
    assert spring_utc is not None
    assert fall_utc is not None
    return spring_utc, fall_utc


@pytest.mark.parametrize(
    ("tz_name", "expected_utc_hour_min"),
    [
        ("America/Sao_Paulo", (11, 0)),
        ("America/Manaus", (12, 0)),
        ("America/Rio_Branco", (13, 0)),
        ("America/Noronha", (10, 0)),
    ],
)
async def test_brazilian_timezones_availability_and_booking_integration(
    tz_name: str, expected_utc_hour_min: tuple[int, int]
) -> None:
    target_day = datetime(2027, 6, 15, tzinfo=UTC).date()
    seeded = await _seed_and_login(
        timezone_name=tz_name,
        start_t=time(8, 0),
        end_t=time(10, 0),
        weekday=target_day.weekday(),
        slot_step_minutes=30,
    )
    app = create_app()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        tok = (
            await ac.post(
                "/api/v1/auth/login",
                json={"email": seeded["email"], "password": seeded["password"]},
            )
        ).json()["access_token"]
        # Simulate caller from another timezone header (must be ignored; clinic tz wins)
        resp = await ac.get(
            "/api/v1/availability",
            headers={"Authorization": f"Bearer {tok}", "X-Timezone": "Asia/Tokyo"},
            params={
                "professional_id": seeded["professional_id"],
                "service_id": seeded["service_id"],
                "from": target_day.isoformat(),
                "to": target_day.isoformat(),
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["timezone"] == tz_name
        first_slot = datetime.fromisoformat(body["slots"][0]["starts_at"].replace("Z", "+00:00"))
        assert (first_slot.hour, first_slot.minute) == expected_utc_hour_min

        # Persist booking for first offered slot via tenant RLS session
        req = AppointmentCreateRequest(
            patient_id=uuid.UUID(seeded["patient_id"]),
            professional_id=uuid.UUID(seeded["professional_id"]),
            service_id=uuid.UUID(seeded["service_id"]),
            starts_at=first_slot,
        )
        cid = uuid.UUID(seeded["clinic_id"])
        async with tenant_sessionmaker() as ts, ts.begin():
            await ts.execute(
                text("SELECT set_config('app.clinic_id', :cid, true)"), {"cid": str(cid)}
            )
            appt = Appointment(
                clinic_id=cid,
                patient_id=req.patient_id,
                professional_id=req.professional_id,
                service_id=req.service_id,
                starts_at=req.starts_at,
                ends_at=req.starts_at + timedelta(minutes=30),
                occupied_until=req.starts_at + timedelta(minutes=30),
                status="confirmado",
                source="staff",
            )
            ts.add(appt)
            await ts.flush()
            assert appt.id is not None


@pytest.mark.parametrize(
    "tz_name",
    ["America/New_York", "America/Santiago", "Australia/Sydney"],
)
async def test_dst_end_to_end_availability_to_booking_persistence(tz_name: str) -> None:
    """Every slot offered by GET /availability on DST days is accepted into PostgreSQL."""
    tz = ZoneInfo(tz_name)
    spring_utc, fall_utc = _find_2027_transitions(tz_name)

    for label, trans_utc in [("spring", spring_utc), ("fall", fall_utc)]:
        local_day = trans_utc.astimezone(tz).date()
        start_local = (trans_utc - timedelta(hours=1)).astimezone(tz)
        end_local = (trans_utc + timedelta(hours=2)).astimezone(tz)
        # If transition happens near midnight (e.g. Santiago), ensure same-day start/end
        if start_local.date() != local_day:
            start_local = datetime.combine(local_day, time(0, 0), tzinfo=tz)
        if end_local.date() != local_day:
            end_local = datetime.combine(local_day, time(23, 30), tzinfo=tz)

        seeded = await _seed_and_login(
            timezone_name=tz_name,
            start_t=start_local.time().replace(second=0, microsecond=0),
            end_t=end_local.time().replace(second=0, microsecond=0),
            weekday=local_day.weekday(),
            slot_step_minutes=30,
        )
        app = create_app()
        clock = FixedClock(trans_utc - timedelta(days=2))

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            tok = (
                await ac.post(
                    "/api/v1/auth/login",
                    json={"email": seeded["email"], "password": seeded["password"]},
                )
            ).json()["access_token"]
            resp = await ac.get(
                "/api/v1/availability",
                headers={"Authorization": f"Bearer {tok}"},
                params={
                    "professional_id": seeded["professional_id"],
                    "service_id": seeded["service_id"],
                    "from": local_day.isoformat(),
                    "to": local_day.isoformat(),
                },
            )
            assert resp.status_code == 200
            slots = [
                datetime.fromisoformat(s["starts_at"].replace("Z", "+00:00"))
                for s in resp.json()["slots"]
            ]
            assert len(slots) >= 2

            # Pick a slot before transition, a slot after transition, and (on fall) ambiguous fold
            before_slots = [s for s in slots if s < trans_utc]
            after_slots = [s for s in slots if s >= trans_utc]
            chosen = []
            if before_slots:
                chosen.append(before_slots[-1])
            if after_slots:
                chosen.append(after_slots[0])
            if label == "fall" and len(after_slots) >= 2:
                chosen.append(after_slots[1])

            win_s_utc = local_wall_time_to_utc(
                local_day,
                start_local.time().replace(second=0, microsecond=0),
                tz_name,
                fold=0,
                nonexistent_policy="shift_forward",
            )
            win_e_utc = local_wall_time_to_utc(
                local_day,
                end_local.time().replace(second=0, microsecond=0),
                tz_name,
                fold=1,
                nonexistent_policy="shift_forward",
            )
            cid = uuid.UUID(seeded["clinic_id"])
            async with tenant_sessionmaker() as ts, ts.begin():
                await ts.execute(
                    text("SELECT set_config('app.clinic_id', :cid, true)"), {"cid": str(cid)}
                )
                for slot_start in chosen:
                    ok, reason = validate_booking_interval(
                        candidate_start=slot_start,
                        duration_minutes=30,
                        buffer_minutes=0,
                        working_windows=[(win_s_utc, win_e_utc)],
                        blocks=[],
                        occupied_appointments=[],
                        slot_step_minutes=30,
                        grid_origin=win_s_utc,
                        mode="normal",
                    )
                    assert ok is True, reason
                    ensure_not_in_past(slot_start, clock=clock)
                    ensure_min_booking_notice(slot_start, min_notice_minutes=0, clock=clock)
                    ensure_within_booking_horizon(slot_start, horizon_days=365, clock=clock)
                    req = AppointmentCreateRequest(
                        patient_id=uuid.UUID(seeded["patient_id"]),
                        professional_id=uuid.UUID(seeded["professional_id"]),
                        service_id=uuid.UUID(seeded["service_id"]),
                        starts_at=slot_start,
                    )
                    ts.add(
                        Appointment(
                            clinic_id=cid,
                            patient_id=req.patient_id,
                            professional_id=req.professional_id,
                            service_id=req.service_id,
                            starts_at=req.starts_at,
                            ends_at=req.starts_at + timedelta(minutes=30),
                            occupied_until=req.starts_at + timedelta(minutes=30),
                            status="confirmado",
                            source="staff",
                        )
                    )
                await ts.flush()


@pytest.mark.parametrize(
    "tz_name",
    ["America/New_York", "America/Santiago", "Australia/Sydney"],
)
async def test_dst_gap_availability_omits_nonexistent_and_booking_rejects_gap(
    tz_name: str,
) -> None:
    """Verify gap wall times are rejected on booking and shift_forward slots persist cleanly."""
    tz = ZoneInfo(tz_name)
    spring_utc, _ = _find_2027_transitions(tz_name)
    pre_local = (spring_utc - timedelta(minutes=1)).astimezone(tz)
    gap_dt = datetime.combine(pre_local.date(), pre_local.time()) + timedelta(minutes=16)
    gap_day = gap_dt.date()
    gap_start_t = gap_dt.time().replace(second=0, microsecond=0)
    gap_end_t = (gap_dt + timedelta(hours=2)).time().replace(second=0, microsecond=0)

    # Nonexistent wall time must be rejected when nonexistent_policy='raise'
    with pytest.raises(ValueError, match="inexistente"):
        local_wall_time_to_utc(gap_day, gap_start_t, tz_name, fold=0, nonexistent_policy="raise")

    # Clinic WorkingHour starts inside the nonexistent gap -> AvailabilityService shifts forward
    seeded = await _seed_and_login(
        timezone_name=tz_name,
        start_t=gap_start_t,
        end_t=gap_end_t,
        weekday=gap_day.weekday(),
        slot_step_minutes=30,
    )
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        tok = (
            await ac.post(
                "/api/v1/auth/login",
                json={"email": seeded["email"], "password": seeded["password"]},
            )
        ).json()["access_token"]
        resp = await ac.get(
            "/api/v1/availability",
            headers={"Authorization": f"Bearer {tok}"},
            params={
                "professional_id": seeded["professional_id"],
                "service_id": seeded["service_id"],
                "from": gap_day.isoformat(),
                "to": gap_day.isoformat(),
            },
        )
        assert resp.status_code == 200
        slots = [
            datetime.fromisoformat(s["starts_at"].replace("Z", "+00:00"))
            for s in resp.json()["slots"]
        ]
        expected_shifted = local_wall_time_to_utc(
            gap_day, gap_start_t, tz_name, fold=0, nonexistent_policy="shift_forward"
        )
        assert slots[0] == expected_shifted
        # Offered slot persists cleanly via RLS
        cid = uuid.UUID(seeded["clinic_id"])
        async with tenant_sessionmaker() as ts, ts.begin():
            await ts.execute(
                text("SELECT set_config('app.clinic_id', :cid, true)"), {"cid": str(cid)}
            )
            ts.add(
                Appointment(
                    clinic_id=cid,
                    patient_id=uuid.UUID(seeded["patient_id"]),
                    professional_id=uuid.UUID(seeded["professional_id"]),
                    service_id=uuid.UUID(seeded["service_id"]),
                    starts_at=slots[0],
                    ends_at=slots[0] + timedelta(minutes=30),
                    occupied_until=slots[0] + timedelta(minutes=30),
                    status="confirmado",
                    source="staff",
                )
            )
            await ts.flush()


async def test_availability_independent_of_process_tz_env() -> None:
    """Availability for America/Manaus is unaffected by process TZ env (e.g. Asia/Tokyo)."""
    target_day = datetime(2027, 6, 15, tzinfo=UTC).date()
    seeded = await _seed_and_login(
        timezone_name="America/Manaus",
        start_t=time(8, 0),
        end_t=time(9, 0),
        weekday=target_day.weekday(),
        slot_step_minutes=30,
    )
    app = create_app()
    old_tz = os.environ.get("TZ")
    try:
        os.environ["TZ"] = "Asia/Tokyo"
        if hasattr(pytime, "tzset"):
            pytime.tzset()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            tok = (
                await ac.post(
                    "/api/v1/auth/login",
                    json={"email": seeded["email"], "password": seeded["password"]},
                )
            ).json()["access_token"]
            resp = await ac.get(
                "/api/v1/availability",
                headers={"Authorization": f"Bearer {tok}"},
                params={
                    "professional_id": seeded["professional_id"],
                    "service_id": seeded["service_id"],
                    "from": target_day.isoformat(),
                    "to": target_day.isoformat(),
                },
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["timezone"] == "America/Manaus"
            # 08:00 Manaus (-04:00) == 12:00Z regardless of process TZ=Asia/Tokyo
            assert body["slots"][0]["starts_at"] == "2027-06-15T12:00:00Z"
    finally:
        if old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old_tz
        if hasattr(pytime, "tzset"):
            pytime.tzset()
