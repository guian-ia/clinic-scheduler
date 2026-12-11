from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.core.appointments import (
    AppointmentStatus,
    InvalidStatusTransitionError,
    ensure_reschedulable_status,
)
from app.core.rbac import Action, Role, authorize
from app.core.tenancy import AuthenticatedUser
from app.schemas.appointments import AppointmentRescheduleRequest


def _make_user(role: Role) -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=uuid.uuid4(),
        clinic_id=None if role == Role.SUPER_ADMIN else uuid.uuid4(),
        role=role,
        professional_id=uuid.uuid4() if role == Role.PROFESSIONAL else None,
    )


def test_reschedule_request_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        AppointmentRescheduleRequest.model_validate(
            {
                "starts_at": datetime(2027, 6, 7, 12, 0, tzinfo=UTC),
                "clinic_id": str(uuid.uuid4()),
            }
        )


def test_reschedule_request_normalizes_timezone_and_reason() -> None:
    br_tz = timezone(timedelta(hours=-3))
    payload = AppointmentRescheduleRequest(
        starts_at=datetime(2027, 6, 7, 9, 0, tzinfo=br_tz),
        reason="   ",
    )
    assert payload.starts_at == datetime(2027, 6, 7, 12, 0, tzinfo=UTC)
    assert payload.reason is None

    with pytest.raises(ValidationError):
        AppointmentRescheduleRequest(
            starts_at=datetime(2027, 6, 7, 12, 0, tzinfo=UTC),
            reason="x" * 301,
        )


@pytest.mark.parametrize(
    "status",
    [
        AppointmentStatus.PENDENTE,
        AppointmentStatus.CONFIRMADO,
        AppointmentStatus.AGUARDANDO_ATENDIMENTO,
        AppointmentStatus.EM_ATENDIMENTO,
    ],
)
def test_ensure_reschedulable_status_allows_non_terminal(status: AppointmentStatus) -> None:
    assert ensure_reschedulable_status(status) == status


@pytest.mark.parametrize(
    "status",
    [
        AppointmentStatus.CONCLUIDO,
        AppointmentStatus.CANCELADO,
        AppointmentStatus.NAO_COMPARECEU,
    ],
)
def test_ensure_reschedulable_status_rejects_terminal(status: AppointmentStatus) -> None:
    with pytest.raises(InvalidStatusTransitionError):
        ensure_reschedulable_status(status)


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (Role.CLINIC_ADMIN, True),
        (Role.RECEPTIONIST, True),
        (Role.PROFESSIONAL, False),
        (Role.SUPER_ADMIN, False),
    ],
)
def test_rbac_appointments_reschedule_matrix(role: Role, expected: bool) -> None:
    assert authorize(_make_user(role), Action.APPOINTMENTS_RESCHEDULE) is expected
