from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.core.appointments import (
    ALLOWED_STATUS_TRANSITIONS,
    TERMINAL_APPOINTMENT_STATUSES,
    AppointmentStatus,
    authorize_status_transition,
)
from app.core.errors import AuthorizationError, InvalidStatusTransitionError
from app.core.rbac import RBACUser, Role
from app.schemas.appointments import AppointmentCancelRequest, AppointmentStatusUpdateRequest


def _make_user(
    role: Role,
    *,
    professional_id: uuid.UUID | None = None,
    permissions: dict[str, bool] | None = None,
) -> RBACUser:
    return RBACUser(
        user_id=uuid.uuid4(),
        clinic_id=uuid.uuid4(),
        role=role,
        professional_id=professional_id,
        permissions=permissions or {},
    )


def test_cancel_and_status_schemas_forbid_extra_and_validate_reason_bounds() -> None:
    with pytest.raises(ValidationError):
        AppointmentCancelRequest.model_validate({"reason": "ok"})
    with pytest.raises(ValidationError):
        AppointmentCancelRequest.model_validate({"reason": "   "})
    with pytest.raises(ValidationError):
        AppointmentCancelRequest.model_validate({"reason": "x" * 501})
    with pytest.raises(ValidationError):
        AppointmentCancelRequest.model_validate({"reason": "Motivo válido", "extra": 1})

    with pytest.raises(ValidationError):
        AppointmentStatusUpdateRequest.model_validate(
            {"to_status": "confirmado", "clinic_id": str(uuid.uuid4())}
        )
    with pytest.raises(ValidationError):
        AppointmentStatusUpdateRequest.model_validate(
            {"to_status": "confirmado", "reason": "x" * 501}
        )


def test_all_allowed_and_forbidden_transitions_including_terminal_and_repeat() -> None:
    admin = _make_user(Role.CLINIC_ADMIN)
    prof_id = uuid.uuid4()

    for current, targets in ALLOWED_STATUS_TRANSITIONS.items():
        for candidate in AppointmentStatus:
            if candidate in targets:
                res_curr, res_tgt = authorize_status_transition(
                    user=admin,
                    resource_professional_id=prof_id,
                    current_status=current,
                    target_status=candidate,
                )
                assert (res_curr, res_tgt) == (current, candidate)
            else:
                with pytest.raises(InvalidStatusTransitionError):
                    authorize_status_transition(
                        user=admin,
                        resource_professional_id=prof_id,
                        current_status=current,
                        target_status=candidate,
                    )

    for terminal in TERMINAL_APPOINTMENT_STATUSES:
        for candidate in AppointmentStatus:
            with pytest.raises(InvalidStatusTransitionError):
                authorize_status_transition(
                    user=admin,
                    resource_professional_id=prof_id,
                    current_status=terminal,
                    target_status=candidate,
                )


def test_rbac_matrix_for_receptionist_and_professional() -> None:
    prof_id = uuid.uuid4()
    other_prof_id = uuid.uuid4()

    recep_ok = _make_user(Role.RECEPTIONIST, permissions={"can_cancel_appointments": True})
    recep_no_cancel = _make_user(
        Role.RECEPTIONIST, permissions={"can_cancel_appointments": False}
    )
    prof_owner = _make_user(Role.PROFESSIONAL, professional_id=prof_id)
    prof_other = _make_user(Role.PROFESSIONAL, professional_id=other_prof_id)

    # Receptionist check-in and cancel
    assert authorize_status_transition(
        user=recep_ok,
        resource_professional_id=prof_id,
        current_status=AppointmentStatus.CONFIRMADO,
        target_status=AppointmentStatus.AGUARDANDO_ATENDIMENTO,
    ) == (AppointmentStatus.CONFIRMADO, AppointmentStatus.AGUARDANDO_ATENDIMENTO)
    assert authorize_status_transition(
        user=recep_ok,
        resource_professional_id=prof_id,
        current_status=AppointmentStatus.PENDENTE,
        target_status=AppointmentStatus.CANCELADO,
    ) == (AppointmentStatus.PENDENTE, AppointmentStatus.CANCELADO)

    with pytest.raises(AuthorizationError):
        authorize_status_transition(
            user=recep_no_cancel,
            resource_professional_id=prof_id,
            current_status=AppointmentStatus.PENDENTE,
            target_status=AppointmentStatus.CANCELADO,
        )

    # Receptionist cannot set clinical statuses
    with pytest.raises(AuthorizationError):
        authorize_status_transition(
            user=recep_ok,
            resource_professional_id=prof_id,
            current_status=AppointmentStatus.AGUARDANDO_ATENDIMENTO,
            target_status=AppointmentStatus.EM_ATENDIMENTO,
        )

    # Professional owner allowed clinical transitions, denied on colleague
    assert authorize_status_transition(
        user=prof_owner,
        resource_professional_id=prof_id,
        current_status=AppointmentStatus.AGUARDANDO_ATENDIMENTO,
        target_status=AppointmentStatus.EM_ATENDIMENTO,
    ) == (AppointmentStatus.AGUARDANDO_ATENDIMENTO, AppointmentStatus.EM_ATENDIMENTO)

    with pytest.raises(AuthorizationError):
        authorize_status_transition(
            user=prof_other,
            resource_professional_id=prof_id,
            current_status=AppointmentStatus.AGUARDANDO_ATENDIMENTO,
            target_status=AppointmentStatus.EM_ATENDIMENTO,
        )
