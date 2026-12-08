from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.clock import Clock
from app.core.errors import (
    AuthorizationError,
    BookingHorizonError,
    InvalidStatusTransitionError,
    MinBookingNoticeError,
    PastDateError,
)
from app.core.rbac import Action, RBACUser, Role, authorize, belongs_to_professional


class AppointmentStatus(StrEnum):
    """Canonical appointment lifecycle statuses (§4.8, §5)."""

    PENDENTE = "pendente"
    CONFIRMADO = "confirmado"
    AGUARDANDO_ATENDIMENTO = "aguardando_atendimento"
    EM_ATENDIMENTO = "em_atendimento"
    CONCLUIDO = "concluido"
    CANCELADO = "cancelado"
    NAO_COMPARECEU = "nao_compareceu"


class PaymentType(StrEnum):
    """Appointment payment modalities (§5)."""

    PARTICULAR = "particular"
    CONVENIO = "convenio"


class AppointmentSource(StrEnum):
    """Appointment creation origin (§5)."""

    PORTAL = "portal"
    STAFF = "staff"
    WAITLIST = "waitlist"


TERMINAL_APPOINTMENT_STATUSES: frozenset[AppointmentStatus] = frozenset(
    {
        AppointmentStatus.CONCLUIDO,
        AppointmentStatus.CANCELADO,
        AppointmentStatus.NAO_COMPARECEU,
    }
)

SLOT_RELEASING_STATUSES: frozenset[AppointmentStatus] = frozenset(
    {
        AppointmentStatus.CANCELADO,
        AppointmentStatus.NAO_COMPARECEU,
    }
)

ALLOWED_STATUS_TRANSITIONS: dict[AppointmentStatus, frozenset[AppointmentStatus]] = {
    AppointmentStatus.PENDENTE: frozenset(
        {AppointmentStatus.CONFIRMADO, AppointmentStatus.CANCELADO}
    ),
    AppointmentStatus.CONFIRMADO: frozenset(
        {
            AppointmentStatus.AGUARDANDO_ATENDIMENTO,
            AppointmentStatus.CANCELADO,
            AppointmentStatus.NAO_COMPARECEU,
        }
    ),
    AppointmentStatus.AGUARDANDO_ATENDIMENTO: frozenset(
        {
            AppointmentStatus.EM_ATENDIMENTO,
            AppointmentStatus.CANCELADO,
            AppointmentStatus.NAO_COMPARECEU,
        }
    ),
    AppointmentStatus.EM_ATENDIMENTO: frozenset({AppointmentStatus.CONCLUIDO}),
    AppointmentStatus.CONCLUIDO: frozenset(),
    AppointmentStatus.CANCELADO: frozenset(),
    AppointmentStatus.NAO_COMPARECEU: frozenset(),
}

# Approved 3C.1 / PLAN-BLOCO-3C §8 restriction for `professional` role on status endpoint
PROFESSIONAL_ALLOWED_TARGET_STATUSES: frozenset[AppointmentStatus] = frozenset(
    {
        AppointmentStatus.EM_ATENDIMENTO,
        AppointmentStatus.CONCLUIDO,
        AppointmentStatus.NAO_COMPARECEU,
    }
)

# Outbox policy: only patient-communicating transitions enqueue `appointment.status_changed`
OUTBOX_NOTIFIABLE_TARGET_STATUSES: frozenset[AppointmentStatus] = frozenset(
    {AppointmentStatus.CONFIRMADO}
)


def _parse_status(value: str | AppointmentStatus) -> AppointmentStatus:
    if isinstance(value, AppointmentStatus):
        return value
    try:
        return AppointmentStatus(value)
    except ValueError as exc:
        raise InvalidStatusTransitionError(f"Status de agendamento inválido: {value}.") from exc


def validate_status_transition(
    current_status: str | AppointmentStatus,
    target_status: str | AppointmentStatus,
) -> tuple[AppointmentStatus, AppointmentStatus]:
    """Validate an appointment state transition against the §4.8 state machine."""
    current = _parse_status(current_status)
    target = _parse_status(target_status)
    allowed = ALLOWED_STATUS_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise InvalidStatusTransitionError(
            f"Transição de '{current.value}' para '{target.value}' não é permitida."
        )
    return current, target


def authorize_status_transition(
    *,
    user: RBACUser,
    resource_professional_id: uuid.UUID,
    current_status: str | AppointmentStatus,
    target_status: str | AppointmentStatus,
) -> tuple[AppointmentStatus, AppointmentStatus]:
    """Enforce RBAC + `*_OWN` scope before validating the state machine transition."""
    current = _parse_status(current_status)
    target = _parse_status(target_status)

    if target == AppointmentStatus.CANCELADO:
        if not authorize(user, Action.APPOINTMENTS_CANCEL):
            raise AuthorizationError("Sem permissão para cancelar agendamentos.")
    elif target == AppointmentStatus.AGUARDANDO_ATENDIMENTO:
        if not authorize(user, Action.APPOINTMENTS_CHECK_IN):
            raise AuthorizationError("Sem permissão para realizar check-in.")
    elif user.role == Role.PROFESSIONAL:
        if not authorize(user, Action.APPOINTMENTS_CLINICAL_STATUS):
            raise AuthorizationError("Sem permissão para alterar status clínico.")
        if not belongs_to_professional(user, resource_professional_id):
            raise AuthorizationError("Profissional só pode alterar suas próprias consultas.")
        if target not in PROFESSIONAL_ALLOWED_TARGET_STATUSES:
            raise AuthorizationError(
                f"Profissional não pode alterar status para '{target.value}'."
            )
    elif user.role == Role.CLINIC_ADMIN:
        if not authorize(user, Action.APPOINTMENTS_CLINICAL_STATUS):
            raise AuthorizationError("Sem permissão para alterar status da consulta.")
    else:
        raise AuthorizationError("Papel sem permissão para alterar status da consulta.")

    return validate_status_transition(current, target)


def should_enqueue_status_change_outbox(target_status: str | AppointmentStatus) -> bool:
    """Return True only when a status transition triggers a patient notification."""
    return _parse_status(target_status) in OUTBOX_NOTIFIABLE_TARGET_STATUSES


def ensure_not_in_past(starts_at: datetime, *, clock: Clock) -> None:
    """Reject scheduling or rescheduling in the past (§4.1)."""
    if starts_at.tzinfo is None:
        raise ValueError("starts_at deve incluir fuso horário.")
    if starts_at.astimezone(UTC) < clock.now():
        raise PastDateError("Não é possível agendar ou reagendar no passado.")


def ensure_min_booking_notice(
    starts_at: datetime,
    *,
    min_notice_minutes: int,
    clock: Clock,
) -> None:
    """Enforce minimum booking notice window (§4.2)."""
    if starts_at.tzinfo is None:
        raise ValueError("starts_at deve incluir fuso horário.")
    if starts_at.astimezone(UTC) < clock.now() + timedelta(minutes=min_notice_minutes):
        raise MinBookingNoticeError("Antecedência mínima de agendamento não atendida.")


def ensure_within_booking_horizon(
    starts_at: datetime,
    *,
    horizon_days: int,
    clock: Clock,
) -> None:
    """Enforce maximum booking horizon in days (§4.3)."""
    if starts_at.tzinfo is None:
        raise ValueError("starts_at deve incluir fuso horário.")
    if starts_at.astimezone(UTC) > clock.now() + timedelta(days=horizon_days):
        raise BookingHorizonError("Horário além do horizonte máximo de agendamento.")


def ensure_reschedulable_status(status: str | AppointmentStatus) -> AppointmentStatus:
    """Ensure an appointment is not in a terminal state before rescheduling (§4.7)."""
    parsed = _parse_status(status)
    if parsed in TERMINAL_APPOINTMENT_STATUSES:
        raise InvalidStatusTransitionError(
            f"Agendamento em estado '{parsed.value}' não pode ser reagendado."
        )
    return parsed


def resolve_clinic_timezone(tz_name: str) -> ZoneInfo:
    """Load an IANA ZoneInfo for a clinic."""
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Fuso horário inválido: {tz_name}.") from exc


def is_ambiguous_local_time(local_date: date, local_time: time, tz_name: str) -> bool:
    """Detect whether a wall-clock time occurs twice during a DST fall-back transition."""
    tz = resolve_clinic_timezone(tz_name)
    dt0 = datetime.combine(local_date, local_time, tzinfo=tz).replace(fold=0)
    dt1 = datetime.combine(local_date, local_time, tzinfo=tz).replace(fold=1)
    return dt0.utcoffset() != dt1.utcoffset()


def local_wall_time_to_utc(
    local_date: date,
    local_time: time,
    tz_name: str,
    *,
    fold: Literal[0, 1] = 0,
    nonexistent_policy: Literal["raise", "shift_forward"] = "raise",
) -> datetime:
    """Convert clinic wall-clock date/time to UTC, handling DST gaps and ambiguity."""
    tz = resolve_clinic_timezone(tz_name)
    local_dt = datetime.combine(local_date, local_time, tzinfo=tz).replace(fold=fold)
    utc_dt = local_dt.astimezone(UTC)
    round_trip = utc_dt.astimezone(tz)

    if round_trip.date() != local_date or round_trip.time() != local_time:
        if nonexistent_policy == "raise":
            raise ValueError(
                "Horário local inexistente devido à transição de horário de verão."
            )
        return utc_dt
    return utc_dt


def utc_to_clinic_local(dt_utc: datetime, tz_name: str) -> datetime:
    """Convert a timezone-aware UTC datetime into the clinic's local timezone."""
    if dt_utc.tzinfo is None:
        raise ValueError("datetime deve incluir fuso horário.")
    tz = resolve_clinic_timezone(tz_name)
    return dt_utc.astimezone(tz)
