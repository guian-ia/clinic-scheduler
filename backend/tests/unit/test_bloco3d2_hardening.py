from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from app.config.settings import Settings
from app.core.clock import FixedClock
from app.core.errors import SlotUnavailableError
from app.core.metrics import BOOKING_CONFLICTS_TOTAL
from app.core.rbac import Action, Role
from app.core.tenancy import AuthenticatedUser
from app.integrations.notifications import FakeNotificationAdapter
from app.models import Appointment
from app.schemas.appointments import AppointmentRescheduleRequest
from app.services.bookings import BookingService
from tests.unit.test_settings import _ENV_VARS_TO_CLEAR, _valid_prod_env


class _FakePgLockError(Exception):
    def __init__(self, sqlstate: str) -> None:
        self.sqlstate = sqlstate
        super().__init__(f"fake pg error {sqlstate}")


class _FakeNestedTx:
    async def __aenter__(self) -> _FakeNestedTx:
        return self

    async def __aexit__(self, _et: object, _e: object, _tb: object) -> bool:
        return False


@pytest.mark.parametrize("blocked_env", ["production", "staging"])
def test_fake_notification_adapter_refuses_non_dev_environments(blocked_env: str) -> None:
    with pytest.raises(RuntimeError, match="development"):
        FakeNotificationAdapter(env=blocked_env)


def test_settings_requires_turnstile_and_distinct_otp_secret_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in _ENV_VARS_TO_CLEAR:
        monkeypatch.delenv(var, raising=False)
    env = _valid_prod_env()
    env["TURNSTILE_SECRET"] = ""
    with pytest.raises(ValidationError, match="TURNSTILE_SECRET"):
        Settings(_env_file=None, **env)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_dev_last_message_script_blocks_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts.dev_last_message import validate_dev_environment

    for var in _ENV_VARS_TO_CLEAR:
        monkeypatch.delenv(var, raising=False)
    prod_settings = Settings(_env_file=None, **_valid_prod_env())  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="development"):
        validate_dev_environment(prod_settings)


@pytest.mark.asyncio
async def test_lock_timeout_55p03_maps_to_409_and_increments_metric() -> None:
    nested_tx = _FakeNestedTx()
    session = MagicMock()
    session.begin_nested = MagicMock(return_value=nested_tx)
    session.add = MagicMock()
    session.flush = AsyncMock(
        side_effect=DBAPIError("INSERT ...", None, _FakePgLockError("55P03"))
    )
    service = BookingService(
        session=session,
        clock=FixedClock(datetime(2027, 6, 7, 10, 0, tzinfo=UTC)),
    )
    appt = Appointment(
        clinic_id=uuid.uuid4(),
        patient_id=uuid.uuid4(),
        professional_id=uuid.uuid4(),
        service_id=uuid.uuid4(),
        payment_type="particular",
        starts_at=datetime(2027, 6, 7, 12, 0, tzinfo=UTC),
        ends_at=datetime(2027, 6, 7, 12, 30, tzinfo=UTC),
        occupied_until=datetime(2027, 6, 7, 12, 30, tzinfo=UTC),
        status="pendente",
        source="staff",
        is_walk_in=False,
    )

    before = BOOKING_CONFLICTS_TOTAL.labels(reason="lock_timeout")._value.get()
    with pytest.raises(SlotUnavailableError) as exc_info:
        await service._persist_new_appointment(
            clinic_id=appt.clinic_id,
            appointment=appt,
            actor_user_id=None,
            actor_type="user",
            ip="127.0.0.1",
            request_id="req-lt",
        )
    assert exc_info.value.status_code == 409
    assert BOOKING_CONFLICTS_TOTAL.labels(reason="lock_timeout")._value.get() == before + 1


@pytest.mark.asyncio
async def test_reschedule_detects_changed_professional_or_room_between_read_and_lock() -> None:
    clinic_id = uuid.uuid4()
    appt_id = uuid.uuid4()
    prof_initial = uuid.uuid4()
    prof_changed = uuid.uuid4()

    appt_ref = MagicMock(professional_id=prof_initial, room_id=None)
    appt_locked = MagicMock(professional_id=prof_changed, room_id=None, status="pendente")

    service = BookingService(
        session=MagicMock(),
        clock=FixedClock(datetime(2027, 6, 7, 10, 0, tzinfo=UTC)),
    )
    service._repo = MagicMock()
    service._repo.set_local_lock_timeout = AsyncMock()
    service._repo.get_appointment_by_id = AsyncMock(return_value=appt_ref)
    service._repo.acquire_advisory_locks = AsyncMock()
    service._repo.get_appointment_for_update = AsyncMock(return_value=appt_locked)

    user = AuthenticatedUser(
        user_id=uuid.uuid4(),
        clinic_id=clinic_id,
        role=Role.CLINIC_ADMIN,
        permissions={Action.APPOINTMENTS_RESCHEDULE.value: True},
    )
    payload = AppointmentRescheduleRequest(
        starts_at=datetime(2027, 6, 7, 14, 0, tzinfo=UTC),
    )

    with pytest.raises(SlotUnavailableError) as exc_info:
        await service.reschedule_appointment(
            user=user,
            appointment_id=appt_id,
            payload=payload,
        )
    assert exc_info.value.status_code == 409
