from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.core.appointments import (
    ALLOWED_STATUS_TRANSITIONS,
    AppointmentStatus,
    PaymentType,
    authorize_status_transition,
    ensure_min_booking_notice,
    ensure_not_in_past,
    ensure_reschedulable_status,
    ensure_within_booking_horizon,
    is_ambiguous_local_time,
    local_wall_time_to_utc,
    resolve_clinic_timezone,
    should_enqueue_status_change_outbox,
    utc_to_clinic_local,
    validate_status_transition,
)
from app.core.clock import FixedClock
from app.core.errors import (
    AuthorizationError,
    BookingHorizonError,
    InvalidStatusTransitionError,
    MinBookingNoticeError,
    PastDateError,
)
from app.core.rbac import RBACUser, Role
from app.schemas.appointments import (
    AppointmentCancelRequest,
    AppointmentCreateRequest,
    AppointmentRescheduleRequest,
    AppointmentStatusUpdateRequest,
    AvailabilityQueryParams,
)

_CLINIC_ID = uuid.uuid4()
_PROF_A = uuid.uuid4()
_PROF_B = uuid.uuid4()


def _make_user(
    role: Role,
    *,
    professional_id: uuid.UUID | None = None,
    permissions: dict[str, bool] | None = None,
) -> RBACUser:
    return RBACUser(
        user_id=uuid.uuid4(),
        clinic_id=_CLINIC_ID,
        role=role,
        professional_id=professional_id,
        permissions=permissions or {},
    )


def test_all_valid_and_invalid_state_transitions() -> None:
    all_statuses = list(AppointmentStatus)
    for current in all_statuses:
        allowed_targets = ALLOWED_STATUS_TRANSITIONS[current]
        for target in all_statuses:
            if target in allowed_targets:
                c_res, t_res = validate_status_transition(current.value, target.value)
                assert c_res == current
                assert t_res == target
            else:
                with pytest.raises(InvalidStatusTransitionError):
                    validate_status_transition(current.value, target.value)

    with pytest.raises(InvalidStatusTransitionError):
        validate_status_transition("status_inexistente", AppointmentStatus.CONFIRMADO)


def test_terminal_states_cannot_reschedule() -> None:
    for terminal in (
        AppointmentStatus.CONCLUIDO,
        AppointmentStatus.CANCELADO,
        AppointmentStatus.NAO_COMPARECEU,
    ):
        with pytest.raises(InvalidStatusTransitionError):
            ensure_reschedulable_status(terminal)

    assert ensure_reschedulable_status(AppointmentStatus.PENDENTE) == AppointmentStatus.PENDENTE
    assert ensure_reschedulable_status(AppointmentStatus.CONFIRMADO) == AppointmentStatus.CONFIRMADO


def test_authorize_status_transition_rbac_and_own_scope() -> None:
    prof_a = _make_user(Role.PROFESSIONAL, professional_id=_PROF_A)
    admin = _make_user(Role.CLINIC_ADMIN)
    rec_ok = _make_user(Role.RECEPTIONIST, permissions={"can_cancel_appointments": True})
    rec_no_cancel = _make_user(Role.RECEPTIONIST, permissions={"can_cancel_appointments": False})

    # Professional: allowed clinical transitions on own appointment
    assert authorize_status_transition(
        user=prof_a,
        resource_professional_id=_PROF_A,
        current_status=AppointmentStatus.AGUARDANDO_ATENDIMENTO,
        target_status=AppointmentStatus.EM_ATENDIMENTO,
    ) == (AppointmentStatus.AGUARDANDO_ATENDIMENTO, AppointmentStatus.EM_ATENDIMENTO)
    assert authorize_status_transition(
        user=prof_a,
        resource_professional_id=_PROF_A,
        current_status=AppointmentStatus.EM_ATENDIMENTO,
        target_status=AppointmentStatus.CONCLUIDO,
    ) == (AppointmentStatus.EM_ATENDIMENTO, AppointmentStatus.CONCLUIDO)
    assert authorize_status_transition(
        user=prof_a,
        resource_professional_id=_PROF_A,
        current_status=AppointmentStatus.CONFIRMADO,
        target_status=AppointmentStatus.NAO_COMPARECEU,
    ) == (AppointmentStatus.CONFIRMADO, AppointmentStatus.NAO_COMPARECEU)

    # Professional blocked on colleague's appointment, cancel, check-in, confirm
    with pytest.raises(AuthorizationError):
        authorize_status_transition(
            user=prof_a,
            resource_professional_id=_PROF_B,
            current_status=AppointmentStatus.AGUARDANDO_ATENDIMENTO,
            target_status=AppointmentStatus.EM_ATENDIMENTO,
        )
    for forbidden in (
        AppointmentStatus.CANCELADO,
        AppointmentStatus.AGUARDANDO_ATENDIMENTO,
        AppointmentStatus.CONFIRMADO,
    ):
        with pytest.raises(AuthorizationError):
            authorize_status_transition(
                user=prof_a,
                resource_professional_id=_PROF_A,
                current_status=AppointmentStatus.PENDENTE,
                target_status=forbidden,
            )

    # Receptionist: cancel depends on permission, check-in allowed, clinical blocked
    assert authorize_status_transition(
        user=rec_ok,
        resource_professional_id=_PROF_A,
        current_status=AppointmentStatus.CONFIRMADO,
        target_status=AppointmentStatus.CANCELADO,
    ) == (AppointmentStatus.CONFIRMADO, AppointmentStatus.CANCELADO)
    with pytest.raises(AuthorizationError):
        authorize_status_transition(
            user=rec_no_cancel,
            resource_professional_id=_PROF_A,
            current_status=AppointmentStatus.CONFIRMADO,
            target_status=AppointmentStatus.CANCELADO,
        )
    with pytest.raises(AuthorizationError):
        authorize_status_transition(
            user=rec_ok,
            resource_professional_id=_PROF_A,
            current_status=AppointmentStatus.AGUARDANDO_ATENDIMENTO,
            target_status=AppointmentStatus.EM_ATENDIMENTO,
        )

    # Clinic admin can confirm pending
    assert authorize_status_transition(
        user=admin,
        resource_professional_id=_PROF_A,
        current_status=AppointmentStatus.PENDENTE,
        target_status=AppointmentStatus.CONFIRMADO,
    ) == (AppointmentStatus.PENDENTE, AppointmentStatus.CONFIRMADO)


def test_outbox_status_change_notification_policy() -> None:
    assert should_enqueue_status_change_outbox(AppointmentStatus.CONFIRMADO) is True
    for non_notifiable in (
        AppointmentStatus.AGUARDANDO_ATENDIMENTO,
        AppointmentStatus.EM_ATENDIMENTO,
        AppointmentStatus.CONCLUIDO,
        AppointmentStatus.NAO_COMPARECEU,
    ):
        assert should_enqueue_status_change_outbox(non_notifiable) is False


def test_clock_domain_time_rules() -> None:
    t0 = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    clock = FixedClock(t0)

    with pytest.raises(PastDateError):
        ensure_not_in_past(t0 - timedelta(minutes=1), clock=clock)
    ensure_not_in_past(t0, clock=clock)

    with pytest.raises(MinBookingNoticeError):
        ensure_min_booking_notice(
            t0 + timedelta(minutes=30),
            min_notice_minutes=60,
            clock=clock,
        )
    ensure_min_booking_notice(t0 + timedelta(minutes=60), min_notice_minutes=60, clock=clock)

    with pytest.raises(BookingHorizonError):
        ensure_within_booking_horizon(t0 + timedelta(days=61), horizon_days=60, clock=clock)
    ensure_within_booking_horizon(t0 + timedelta(days=60), horizon_days=60, clock=clock)


def test_timezones_ambiguous_and_nonexistent_dst_times() -> None:
    with pytest.raises(ValueError):
        resolve_clinic_timezone("Invalid/Timezone")

    # Standard timezone conversion across Sao Paulo (-03) and Manaus (-04)
    sp_utc = local_wall_time_to_utc(date(2026, 12, 8), time(9, 0), "America/Sao_Paulo")
    manaus_utc = local_wall_time_to_utc(date(2026, 12, 8), time(9, 0), "America/Manaus")
    assert sp_utc == datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    assert manaus_utc == datetime(2026, 12, 8, 13, 0, tzinfo=UTC)
    assert utc_to_clinic_local(sp_utc, "America/Sao_Paulo").hour == 9

    # Ambiguous fall-back time in America/New_York: 2026-11-01 01:30 occurs twice
    assert is_ambiguous_local_time(date(2026, 11, 1), time(1, 30), "America/New_York") is True
    first_utc = local_wall_time_to_utc(
        date(2026, 11, 1),
        time(1, 30),
        "America/New_York",
        fold=0,
    )
    second_utc = local_wall_time_to_utc(
        date(2026, 11, 1),
        time(1, 30),
        "America/New_York",
        fold=1,
    )
    assert (second_utc - first_utc) == timedelta(hours=1)

    # Nonexistent spring-forward time in America/New_York: 2026-03-08 02:30
    with pytest.raises(ValueError):
        local_wall_time_to_utc(
            date(2026, 3, 8),
            time(2, 30),
            "America/New_York",
            nonexistent_policy="raise",
        )
    shifted = local_wall_time_to_utc(
        date(2026, 3, 8),
        time(2, 30),
        "America/New_York",
        nonexistent_policy="shift_forward",
    )
    assert shifted.tzinfo == UTC


def test_appointment_and_availability_schemas_validation() -> None:
    sp_dt = datetime(2026, 12, 10, 10, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))
    created = AppointmentCreateRequest(
        patient_id=uuid.uuid4(),
        professional_id=uuid.uuid4(),
        service_id=uuid.uuid4(),
        payment_type=PaymentType.PARTICULAR,
        starts_at=sp_dt,
        is_walk_in=True,
    )
    assert created.starts_at == datetime(2026, 12, 10, 13, 0, tzinfo=UTC)

    # Naive datetime rejected
    with pytest.raises(ValidationError):
        AppointmentCreateRequest(
            patient_id=uuid.uuid4(),
            professional_id=uuid.uuid4(),
            service_id=uuid.uuid4(),
            starts_at=datetime(2026, 12, 10, 10, 0),
        )

    # Payment type / insurance_id consistency
    with pytest.raises(ValidationError):
        AppointmentCreateRequest(
            patient_id=uuid.uuid4(),
            professional_id=uuid.uuid4(),
            service_id=uuid.uuid4(),
            payment_type=PaymentType.CONVENIO,
            insurance_id=None,
            starts_at=sp_dt,
        )
    with pytest.raises(ValidationError):
        AppointmentCreateRequest(
            patient_id=uuid.uuid4(),
            professional_id=uuid.uuid4(),
            service_id=uuid.uuid4(),
            payment_type=PaymentType.PARTICULAR,
            insurance_id=uuid.uuid4(),
            starts_at=sp_dt,
        )

    # Cancel reason mandatory and non-blank
    with pytest.raises(ValidationError):
        AppointmentCancelRequest(reason="   ")
    with pytest.raises(ValidationError):
        AppointmentCancelRequest(reason="ab")
    assert AppointmentCancelRequest(reason="  Paciente solicitou  ").reason == "Paciente solicitou"

    resched = AppointmentRescheduleRequest(starts_at=sp_dt, reason="  Ajuste  ")
    assert resched.starts_at == datetime(2026, 12, 10, 13, 0, tzinfo=UTC)
    assert resched.reason == "Ajuste"

    status_req = AppointmentStatusUpdateRequest(to_status=AppointmentStatus.EM_ATENDIMENTO)
    assert status_req.to_status == AppointmentStatus.EM_ATENDIMENTO

    # AvailabilityQueryParams range validation
    with pytest.raises(ValidationError):
        AvailabilityQueryParams(
            professional_id=uuid.uuid4(),
            service_id=uuid.uuid4(),
            date_from=date(2026, 12, 10),
            date_to=date(2026, 12, 9),
        )
    with pytest.raises(ValidationError):
        AvailabilityQueryParams(
            professional_id=uuid.uuid4(),
            service_id=uuid.uuid4(),
            date_from=date(2026, 12, 1),
            date_to=date(2027, 1, 5),
        )
