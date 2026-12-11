from __future__ import annotations

import uuid

import pytest

from app.core.appointments import (
    SLOT_RELEASING_STATUSES,
    AppointmentStatus,
    authorize_status_transition,
)
from app.core.errors import AuthorizationError, InvalidStatusTransitionError
from app.core.rbac import Action, RBACUser, Role, authorize


def _make_user(
    role: Role,
    *,
    professional_id: uuid.UUID | None = None,
) -> RBACUser:
    return RBACUser(
        user_id=uuid.uuid4(),
        clinic_id=None if role == Role.SUPER_ADMIN else uuid.uuid4(),
        role=role,
        professional_id=professional_id,
    )


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (Role.CLINIC_ADMIN, True),
        (Role.RECEPTIONIST, True),
        (Role.PROFESSIONAL, False),
        (Role.SUPER_ADMIN, False),
    ],
)
def test_rbac_check_in_permission_matrix(role: Role, expected: bool) -> None:
    assert authorize(_make_user(role), Action.APPOINTMENTS_CHECK_IN) is expected


@pytest.mark.parametrize("role", [Role.CLINIC_ADMIN, Role.RECEPTIONIST])
def test_authorize_status_transition_check_in_allowed(role: Role) -> None:
    current, target = authorize_status_transition(
        user=_make_user(role),
        resource_professional_id=uuid.uuid4(),
        current_status=AppointmentStatus.CONFIRMADO,
        target_status=AppointmentStatus.AGUARDANDO_ATENDIMENTO,
    )
    assert current == AppointmentStatus.CONFIRMADO
    assert target == AppointmentStatus.AGUARDANDO_ATENDIMENTO


def test_authorize_status_transition_check_in_denies_professional() -> None:
    prof_id = uuid.uuid4()
    with pytest.raises(AuthorizationError):
        authorize_status_transition(
            user=_make_user(Role.PROFESSIONAL, professional_id=prof_id),
            resource_professional_id=prof_id,
            current_status=AppointmentStatus.CONFIRMADO,
            target_status=AppointmentStatus.AGUARDANDO_ATENDIMENTO,
        )


@pytest.mark.parametrize(
    "invalid_current",
    [
        AppointmentStatus.PENDENTE,
        AppointmentStatus.AGUARDANDO_ATENDIMENTO,
        AppointmentStatus.EM_ATENDIMENTO,
        AppointmentStatus.CONCLUIDO,
        AppointmentStatus.CANCELADO,
        AppointmentStatus.NAO_COMPARECEU,
    ],
)
def test_authorize_status_transition_check_in_rejects_non_confirmed(
    invalid_current: AppointmentStatus,
) -> None:
    with pytest.raises(InvalidStatusTransitionError):
        authorize_status_transition(
            user=_make_user(Role.RECEPTIONIST),
            resource_professional_id=uuid.uuid4(),
            current_status=invalid_current,
            target_status=AppointmentStatus.AGUARDANDO_ATENDIMENTO,
        )


def test_check_in_status_does_not_release_slot() -> None:
    assert AppointmentStatus.AGUARDANDO_ATENDIMENTO not in SLOT_RELEASING_STATUSES
