from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import DBAPIError

from app.core.appointments import AppointmentSource, AppointmentStatus, PaymentType
from app.core.clock import FixedClock
from app.core.errors import SlotUnavailableError
from app.core.metrics import BOOKING_CONFLICTS_TOTAL, BOOKING_DEADLOCKS_TOTAL
from app.models import Appointment
from app.services.bookings import BookingService, compute_booking_lock_keys


class _FakePgError(Exception):
    def __init__(self, sqlstate: str, constraint_name: str | None = None) -> None:
        self.sqlstate = sqlstate
        self.constraint_name = constraint_name
        super().__init__(f"fake pg error {sqlstate}")


class _FakeNestedTx:
    def __init__(self) -> None:
        self.rolled_back = False

    async def __aenter__(self) -> _FakeNestedTx:
        return self

    async def __aexit__(self, exc_type: object, _exc: object, _tb: object) -> bool:
        if exc_type is not None:
            self.rolled_back = True
        return False


def test_compute_booking_lock_keys_are_sorted_unique_and_deterministic() -> None:
    prof_id = uuid.uuid4()
    room_a = uuid.uuid4()
    room_b = uuid.uuid4()

    keys1 = compute_booking_lock_keys(professional_id=prof_id, room_ids=[room_b, room_a, room_a])
    keys2 = compute_booking_lock_keys(professional_id=prof_id, room_ids=[room_a, room_b])

    assert keys1 == keys2
    assert len(keys1) == 3
    assert keys1 == sorted(keys1)
    assert all(-(2**63) <= k < 2**63 for k in keys1)


@pytest.mark.asyncio
@pytest.mark.parametrize("sqlstate", ["40P01", "40001"])
async def test_persist_new_appointment_maps_40p01_and_40001_to_409_and_increments_metrics(
    sqlstate: str,
) -> None:
    nested_tx = _FakeNestedTx()
    session = MagicMock()
    session.begin_nested = MagicMock(return_value=nested_tx)
    session.add = MagicMock()
    session.flush = AsyncMock(
        side_effect=DBAPIError(
            "INSERT INTO appointments ...",
            None,
            _FakePgError(sqlstate),
        )
    )

    service = BookingService(
        session=session,
        clock=FixedClock(datetime(2027, 6, 7, 10, 0, tzinfo=UTC)),
    )
    clinic_id = uuid.uuid4()
    starts_at = datetime(2027, 6, 7, 12, 0, tzinfo=UTC)
    appt = Appointment(
        clinic_id=clinic_id,
        patient_id=uuid.uuid4(),
        professional_id=uuid.uuid4(),
        service_id=uuid.uuid4(),
        room_id=None,
        insurance_id=None,
        payment_type=PaymentType.PARTICULAR.value,
        starts_at=starts_at,
        ends_at=starts_at + timedelta(minutes=30),
        occupied_until=starts_at + timedelta(minutes=30),
        status=AppointmentStatus.PENDENTE.value,
        source=AppointmentSource.STAFF.value,
        is_walk_in=False,
    )

    before_deadlocks = BOOKING_DEADLOCKS_TOTAL._value.get()
    before_retry = BOOKING_CONFLICTS_TOTAL.labels(reason="deadlock_retry")._value.get()

    with pytest.raises(SlotUnavailableError) as exc_info:
        await service._persist_new_appointment(
            clinic_id=clinic_id,
            appointment=appt,
            actor_user_id=None,
            actor_type="user",
            ip="127.0.0.1",
            request_id="req-1",
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.error_code == "slot_unavailable"
    assert sqlstate not in exc_info.value.detail
    assert nested_tx.rolled_back is True
    assert BOOKING_DEADLOCKS_TOTAL._value.get() == before_deadlocks + 1
    assert BOOKING_CONFLICTS_TOTAL.labels(reason="deadlock_retry")._value.get() == before_retry + 1
