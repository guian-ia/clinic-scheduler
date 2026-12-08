from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Role(StrEnum):
    """Fixed system RBAC roles (§3)."""

    SUPER_ADMIN = "super_admin"
    CLINIC_ADMIN = "clinic_admin"
    PROFESSIONAL = "professional"
    RECEPTIONIST = "receptionist"


class Action(StrEnum):
    """Granular authorization actions matching §3 RBAC matrix."""

    PLATFORM_CLINICS_MANAGE = "platform.clinics.manage"
    PLATFORM_PLANS_MANAGE = "platform.plans.manage"
    PLATFORM_METRICS_READ = "platform.metrics.read"

    CLINIC_SETTINGS_MANAGE = "clinic.settings.manage"
    USERS_MANAGE = "users.manage"

    CATALOG_READ = "catalog.read"
    CATALOG_WRITE = "catalog.write"

    PROFESSIONALS_READ = "professionals.read"
    PROFESSIONALS_WRITE = "professionals.write"
    WORKING_HOURS_READ_OWN = "working_hours.read_own"
    WORKING_HOURS_WRITE = "working_hours.write"

    SCHEDULE_BLOCKS_WRITE_OWN = "schedule_blocks.write_own"
    SCHEDULE_BLOCKS_WRITE_ANY = "schedule_blocks.write_any"

    APPOINTMENTS_READ_ALL = "appointments.read_all"
    APPOINTMENTS_READ_OWN = "appointments.read_own"
    APPOINTMENTS_CREATE = "appointments.create"
    APPOINTMENTS_CREATE_WALK_IN = "appointments.create_walk_in"
    APPOINTMENTS_RESCHEDULE = "appointments.reschedule"
    APPOINTMENTS_CANCEL = "appointments.cancel"
    APPOINTMENTS_CHECK_IN = "appointments.check_in"
    APPOINTMENTS_CLINICAL_STATUS = "appointments.clinical_status"

    PATIENTS_READ_ALL = "patients.read_all"
    PATIENTS_READ_OWN = "patients.read_own"
    PATIENTS_WRITE = "patients.write"
    PATIENTS_CONTACT_VIEW = "patients.contact_view"
    PATIENTS_LGPD_EXPORT = "patients.lgpd_export"
    PATIENTS_LGPD_ANONYMIZE = "patients.lgpd_anonymize"

    WAITLIST_READ = "waitlist.read"
    WAITLIST_MANAGE = "waitlist.manage"

    BILLING_MANAGE = "billing.manage"
    AUDIT_LOGS_READ = "audit_logs.read"


RBAC_MATRIX: dict[Action, frozenset[Role]] = {
    Action.PLATFORM_CLINICS_MANAGE: frozenset({Role.SUPER_ADMIN}),
    Action.PLATFORM_PLANS_MANAGE: frozenset({Role.SUPER_ADMIN}),
    Action.PLATFORM_METRICS_READ: frozenset({Role.SUPER_ADMIN}),
    Action.CLINIC_SETTINGS_MANAGE: frozenset({Role.CLINIC_ADMIN}),
    Action.USERS_MANAGE: frozenset({Role.CLINIC_ADMIN}),
    Action.CATALOG_READ: frozenset({Role.CLINIC_ADMIN, Role.PROFESSIONAL, Role.RECEPTIONIST}),
    Action.CATALOG_WRITE: frozenset({Role.CLINIC_ADMIN}),
    Action.PROFESSIONALS_READ: frozenset({Role.CLINIC_ADMIN, Role.RECEPTIONIST}),
    Action.PROFESSIONALS_WRITE: frozenset({Role.CLINIC_ADMIN}),
    Action.WORKING_HOURS_READ_OWN: frozenset(
        {Role.CLINIC_ADMIN, Role.PROFESSIONAL, Role.RECEPTIONIST}
    ),
    Action.WORKING_HOURS_WRITE: frozenset({Role.CLINIC_ADMIN}),
    Action.SCHEDULE_BLOCKS_WRITE_OWN: frozenset(
        {Role.CLINIC_ADMIN, Role.PROFESSIONAL, Role.RECEPTIONIST}
    ),
    Action.SCHEDULE_BLOCKS_WRITE_ANY: frozenset({Role.CLINIC_ADMIN, Role.RECEPTIONIST}),
    Action.APPOINTMENTS_READ_ALL: frozenset({Role.CLINIC_ADMIN, Role.RECEPTIONIST}),
    Action.APPOINTMENTS_READ_OWN: frozenset(
        {Role.CLINIC_ADMIN, Role.PROFESSIONAL, Role.RECEPTIONIST}
    ),
    Action.APPOINTMENTS_CREATE: frozenset({Role.CLINIC_ADMIN, Role.RECEPTIONIST}),
    Action.APPOINTMENTS_CREATE_WALK_IN: frozenset({Role.CLINIC_ADMIN, Role.RECEPTIONIST}),
    Action.APPOINTMENTS_RESCHEDULE: frozenset({Role.CLINIC_ADMIN, Role.RECEPTIONIST}),
    Action.APPOINTMENTS_CANCEL: frozenset({Role.CLINIC_ADMIN, Role.RECEPTIONIST}),
    Action.APPOINTMENTS_CHECK_IN: frozenset({Role.CLINIC_ADMIN, Role.RECEPTIONIST}),
    Action.APPOINTMENTS_CLINICAL_STATUS: frozenset({Role.CLINIC_ADMIN, Role.PROFESSIONAL}),
    Action.PATIENTS_READ_ALL: frozenset({Role.CLINIC_ADMIN, Role.RECEPTIONIST}),
    Action.PATIENTS_READ_OWN: frozenset(
        {Role.CLINIC_ADMIN, Role.PROFESSIONAL, Role.RECEPTIONIST}
    ),
    Action.PATIENTS_WRITE: frozenset({Role.CLINIC_ADMIN, Role.RECEPTIONIST}),
    Action.PATIENTS_CONTACT_VIEW: frozenset({Role.CLINIC_ADMIN, Role.RECEPTIONIST}),
    Action.PATIENTS_LGPD_EXPORT: frozenset({Role.CLINIC_ADMIN}),
    Action.PATIENTS_LGPD_ANONYMIZE: frozenset({Role.CLINIC_ADMIN}),
    Action.WAITLIST_READ: frozenset({Role.CLINIC_ADMIN, Role.PROFESSIONAL, Role.RECEPTIONIST}),
    Action.WAITLIST_MANAGE: frozenset({Role.CLINIC_ADMIN, Role.RECEPTIONIST}),
    Action.BILLING_MANAGE: frozenset({Role.CLINIC_ADMIN}),
    Action.AUDIT_LOGS_READ: frozenset({Role.CLINIC_ADMIN}),
}

RECEPTIONIST_PERMISSION_MAP: dict[Action, str] = {
    Action.APPOINTMENTS_CANCEL: "can_cancel_appointments",
    Action.PATIENTS_CONTACT_VIEW: "can_view_patient_contact",
    Action.WAITLIST_MANAGE: "can_manage_waitlist",
    Action.APPOINTMENTS_CREATE_WALK_IN: "can_create_walk_in",
}

_PROFESSIONAL_OWNED_ACTIONS: frozenset[Action] = frozenset(
    {
        Action.WORKING_HOURS_READ_OWN,
        Action.SCHEDULE_BLOCKS_WRITE_OWN,
        Action.APPOINTMENTS_READ_OWN,
        Action.APPOINTMENTS_CLINICAL_STATUS,
        Action.PATIENTS_READ_OWN,
    }
)


@dataclass(frozen=True)
class RBACUser:
    """Minimal user identity and permissions evaluated by RBAC."""

    user_id: uuid.UUID
    clinic_id: uuid.UUID | None
    role: Role
    professional_id: uuid.UUID | None = None
    permissions: dict[str, bool] = field(default_factory=dict)


def belongs_to_professional(
    user: RBACUser,
    resource_professional_id: uuid.UUID | None,
) -> bool:
    """Return True when resource_professional_id matches the authenticated professional."""
    if user.professional_id is None or resource_professional_id is None:
        return False
    return user.professional_id == resource_professional_id


def authorize(user: RBACUser, action: Action, resource: Any = None) -> bool:
    """Evaluate central §3 RBAC matrix, receptionist JSONB permissions, and professional scope."""
    allowed_roles = RBAC_MATRIX.get(action, frozenset())
    if user.role not in allowed_roles:
        return False

    if user.role == Role.RECEPTIONIST:
        perm_key = RECEPTIONIST_PERMISSION_MAP.get(action)
        if perm_key is not None and not bool(user.permissions.get(perm_key, True)):
            return False

    if (
        user.role == Role.PROFESSIONAL
        and action in _PROFESSIONAL_OWNED_ACTIONS
        and resource is not None
    ):
        res_prof_id = getattr(resource, "professional_id", None)
        return belongs_to_professional(user, res_prof_id)

    return True
