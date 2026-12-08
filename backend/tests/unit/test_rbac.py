from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest

from app.core.rbac import (
    Action,
    RBACUser,
    Role,
    authorize,
    belongs_to_professional,
)


@dataclass(frozen=True)
class _Resource:
    professional_id: uuid.UUID | None = None


_PROF_ID = uuid.uuid4()
_OTHER_PROF_ID = uuid.uuid4()


def _make_user(
    role: Role,
    *,
    professional_id: uuid.UUID | None = None,
    permissions: dict[str, bool] | None = None,
) -> RBACUser:
    return RBACUser(
        user_id=uuid.uuid4(),
        clinic_id=None if role == Role.SUPER_ADMIN else uuid.uuid4(),
        role=role,
        professional_id=professional_id,
        permissions=permissions or {},
    )


_EXPECTED_MATRIX: list[tuple[Role, Action, bool]] = [
    # Platform actions
    (Role.SUPER_ADMIN, Action.PLATFORM_CLINICS_MANAGE, True),
    (Role.CLINIC_ADMIN, Action.PLATFORM_CLINICS_MANAGE, False),
    (Role.PROFESSIONAL, Action.PLATFORM_CLINICS_MANAGE, False),
    (Role.RECEPTIONIST, Action.PLATFORM_CLINICS_MANAGE, False),
    (Role.SUPER_ADMIN, Action.PLATFORM_PLANS_MANAGE, True),
    (Role.CLINIC_ADMIN, Action.PLATFORM_PLANS_MANAGE, False),
    (Role.SUPER_ADMIN, Action.PLATFORM_METRICS_READ, True),
    (Role.CLINIC_ADMIN, Action.PLATFORM_METRICS_READ, False),
    # Clinic settings & team
    (Role.SUPER_ADMIN, Action.CLINIC_SETTINGS_MANAGE, False),
    (Role.CLINIC_ADMIN, Action.CLINIC_SETTINGS_MANAGE, True),
    (Role.PROFESSIONAL, Action.CLINIC_SETTINGS_MANAGE, False),
    (Role.RECEPTIONIST, Action.CLINIC_SETTINGS_MANAGE, False),
    (Role.CLINIC_ADMIN, Action.USERS_MANAGE, True),
    (Role.PROFESSIONAL, Action.USERS_MANAGE, False),
    (Role.RECEPTIONIST, Action.USERS_MANAGE, False),
    # Catalog
    (Role.CLINIC_ADMIN, Action.CATALOG_WRITE, True),
    (Role.PROFESSIONAL, Action.CATALOG_WRITE, False),
    (Role.RECEPTIONIST, Action.CATALOG_WRITE, False),
    (Role.CLINIC_ADMIN, Action.CATALOG_READ, True),
    (Role.PROFESSIONAL, Action.CATALOG_READ, True),
    (Role.RECEPTIONIST, Action.CATALOG_READ, True),
    (Role.SUPER_ADMIN, Action.CATALOG_READ, False),
    # Professionals & working hours
    (Role.CLINIC_ADMIN, Action.PROFESSIONALS_WRITE, True),
    (Role.PROFESSIONAL, Action.PROFESSIONALS_WRITE, False),
    (Role.RECEPTIONIST, Action.PROFESSIONALS_READ, True),
    (Role.PROFESSIONAL, Action.WORKING_HOURS_READ_OWN, True),
    # Schedule blocks
    (Role.CLINIC_ADMIN, Action.SCHEDULE_BLOCKS_WRITE_ANY, True),
    (Role.RECEPTIONIST, Action.SCHEDULE_BLOCKS_WRITE_ANY, True),
    (Role.PROFESSIONAL, Action.SCHEDULE_BLOCKS_WRITE_ANY, False),
    (Role.PROFESSIONAL, Action.SCHEDULE_BLOCKS_WRITE_OWN, True),
    # Appointments
    (Role.CLINIC_ADMIN, Action.APPOINTMENTS_READ_ALL, True),
    (Role.RECEPTIONIST, Action.APPOINTMENTS_READ_ALL, True),
    (Role.PROFESSIONAL, Action.APPOINTMENTS_READ_ALL, False),
    (Role.PROFESSIONAL, Action.APPOINTMENTS_READ_OWN, True),
    (Role.CLINIC_ADMIN, Action.APPOINTMENTS_CREATE, True),
    (Role.RECEPTIONIST, Action.APPOINTMENTS_CREATE, True),
    (Role.PROFESSIONAL, Action.APPOINTMENTS_CREATE, False),
    (Role.RECEPTIONIST, Action.APPOINTMENTS_CREATE_WALK_IN, True),
    (Role.RECEPTIONIST, Action.APPOINTMENTS_CANCEL, True),
    (Role.CLINIC_ADMIN, Action.APPOINTMENTS_CHECK_IN, True),
    (Role.RECEPTIONIST, Action.APPOINTMENTS_CHECK_IN, True),
    (Role.PROFESSIONAL, Action.APPOINTMENTS_CHECK_IN, False),
    (Role.CLINIC_ADMIN, Action.APPOINTMENTS_CLINICAL_STATUS, True),
    (Role.PROFESSIONAL, Action.APPOINTMENTS_CLINICAL_STATUS, True),
    (Role.RECEPTIONIST, Action.APPOINTMENTS_CLINICAL_STATUS, False),
    # Patients & LGPD
    (Role.CLINIC_ADMIN, Action.PATIENTS_WRITE, True),
    (Role.RECEPTIONIST, Action.PATIENTS_WRITE, True),
    (Role.PROFESSIONAL, Action.PATIENTS_WRITE, False),
    (Role.PROFESSIONAL, Action.PATIENTS_READ_OWN, True),
    (Role.RECEPTIONIST, Action.PATIENTS_CONTACT_VIEW, True),
    (Role.CLINIC_ADMIN, Action.PATIENTS_LGPD_EXPORT, True),
    (Role.RECEPTIONIST, Action.PATIENTS_LGPD_EXPORT, False),
    (Role.CLINIC_ADMIN, Action.PATIENTS_LGPD_ANONYMIZE, True),
    (Role.PROFESSIONAL, Action.PATIENTS_LGPD_ANONYMIZE, False),
    # Waitlist, billing, audit
    (Role.RECEPTIONIST, Action.WAITLIST_MANAGE, True),
    (Role.PROFESSIONAL, Action.WAITLIST_READ, True),
    (Role.PROFESSIONAL, Action.WAITLIST_MANAGE, False),
    (Role.CLINIC_ADMIN, Action.BILLING_MANAGE, True),
    (Role.RECEPTIONIST, Action.BILLING_MANAGE, False),
    (Role.CLINIC_ADMIN, Action.AUDIT_LOGS_READ, True),
    (Role.RECEPTIONIST, Action.AUDIT_LOGS_READ, False),
]


@pytest.mark.parametrize(("role", "action", "expected"), _EXPECTED_MATRIX)
def test_rbac_matrix(role: Role, action: Action, expected: bool) -> None:
    prof_id = _PROF_ID if role == Role.PROFESSIONAL else None
    user = _make_user(role, professional_id=prof_id)
    resource = _Resource(professional_id=prof_id)
    assert authorize(user, action, resource) is expected


@pytest.mark.parametrize(
    ("perm_key", "action"),
    [
        ("can_cancel_appointments", Action.APPOINTMENTS_CANCEL),
        ("can_view_patient_contact", Action.PATIENTS_CONTACT_VIEW),
        ("can_manage_waitlist", Action.WAITLIST_MANAGE),
        ("can_create_walk_in", Action.APPOINTMENTS_CREATE_WALK_IN),
    ],
)
def test_receptionist_granular_permissions(perm_key: str, action: Action) -> None:
    allowed_default = _make_user(Role.RECEPTIONIST)
    denied = _make_user(Role.RECEPTIONIST, permissions={perm_key: False})
    assert authorize(allowed_default, action) is True
    assert authorize(denied, action) is False


def test_professional_scope_helper() -> None:
    prof = _make_user(Role.PROFESSIONAL, professional_id=_PROF_ID)
    own_res = _Resource(professional_id=_PROF_ID)
    other_res = _Resource(professional_id=_OTHER_PROF_ID)

    assert belongs_to_professional(prof, _PROF_ID) is True
    assert belongs_to_professional(prof, _OTHER_PROF_ID) is False
    assert belongs_to_professional(prof, None) is False

    assert authorize(prof, Action.APPOINTMENTS_READ_OWN, own_res) is True
    assert authorize(prof, Action.APPOINTMENTS_READ_OWN, other_res) is False
    assert authorize(prof, Action.APPOINTMENTS_CLINICAL_STATUS, other_res) is False
    assert authorize(prof, Action.SCHEDULE_BLOCKS_WRITE_OWN, other_res) is False
