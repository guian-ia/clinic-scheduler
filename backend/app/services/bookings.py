from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from datetime import datetime, time, timedelta

import structlog
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import get_settings
from app.core.appointments import (
    SLOT_RELEASING_STATUSES,
    AppointmentSource,
    AppointmentStatus,
    PaymentType,
    authorize_status_transition,
    ensure_min_booking_notice,
    ensure_not_in_past,
    ensure_reschedulable_status,
    ensure_within_booking_horizon,
    local_wall_time_to_utc,
    utc_to_clinic_local,
)
from app.core.clock import Clock
from app.core.errors import (
    DEADLOCK_DETECTED,
    EXCLUSION_VIOLATION,
    LOCK_NOT_AVAILABLE,
    SERIALIZATION_FAILURE,
    AppError,
    AuthorizationError,
    ConflictError,
    NotFoundError,
    SlotUnavailableError,
    extract_pg_sqlstate,
)
from app.core.metrics import BOOKING_CONFLICTS_TOTAL, BOOKING_DEADLOCKS_TOTAL
from app.core.rbac import Action, Role, authorize, belongs_to_professional
from app.core.tenancy import AuthenticatedUser
from app.models import Appointment, AppointmentStatusHistory, Patient
from app.repositories.availability import AvailabilityRepository
from app.repositories.bookings import BookingRepository
from app.schemas.appointments import (
    AppointmentCreateRequest,
    AppointmentDetailResponse,
    AppointmentListQuery,
    AppointmentPatientSummary,
    AppointmentReadResponse,
    AppointmentRescheduleRequest,
    AppointmentResponse,
    AppointmentStatusHistoryResponse,
)
from app.services.audit import AuditService
from app.services.scheduling_rules import (
    build_working_windows_for_day,
    validate_appointment_span,
    validate_booking_interval,
)

logger = structlog.get_logger(__name__)

_IDEMPOTENCY_TTL = timedelta(hours=24)
_CREATE_ROUTE_KEY = "POST:/api/v1/appointments"


def _hash_idempotency_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()


def _hash_create_payload(payload: AppointmentCreateRequest) -> str:
    canonical = json.dumps(payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _extract_constraint_name(exc: DBAPIError) -> str | None:
    orig = exc.orig
    diag = getattr(orig, "diag", None)
    if diag is not None:
        name = getattr(diag, "constraint_name", None)
        if isinstance(name, str):
            return name
    cause = getattr(orig, "__cause__", None)
    if cause is not None:
        name = getattr(cause, "constraint_name", None)
        if isinstance(name, str):
            return name
    return None


def _advisory_key(namespace: str, entity_id: uuid.UUID) -> int:
    digest = hashlib.blake2b(
        f"{namespace}:{entity_id}".encode("ascii"),
        digest_size=8,
    ).digest()
    return int.from_bytes(digest, byteorder="big", signed=True)


def compute_booking_lock_keys(
    *,
    professional_id: uuid.UUID,
    room_ids: Sequence[uuid.UUID | None],
) -> list[int]:
    """Build sorted, deduplicated 64-bit advisory lock keys for professional and rooms."""
    keys = {_advisory_key("prof", professional_id)}
    for rid in room_ids:
        if rid is not None:
            keys.add(_advisory_key("room", rid))
    return sorted(keys)


def _handle_booking_db_conflict(
    *,
    exc: DBAPIError,
    clinic_id: uuid.UUID,
    event_name: str,
) -> None:
    sqlstate = extract_pg_sqlstate(exc)
    if sqlstate == EXCLUSION_VIOLATION:
        constraint = _extract_constraint_name(exc)
        reason = (
            "overlap_room"
            if constraint is not None and "room" in constraint
            else "overlap_professional"
        )
        BOOKING_CONFLICTS_TOTAL.labels(reason=reason).inc()
        logger.warning(
            event_name,
            clinic_id=str(clinic_id),
            constraint=constraint,
            sqlstate=sqlstate,
        )
        raise SlotUnavailableError(
            "Horário indisponível para o profissional ou sala selecionados."
        ) from exc
    if sqlstate in (DEADLOCK_DETECTED, SERIALIZATION_FAILURE):
        BOOKING_DEADLOCKS_TOTAL.inc()
        BOOKING_CONFLICTS_TOTAL.labels(reason="deadlock_retry").inc()
        logger.warning(
            "booking_db_concurrency_abort",
            clinic_id=str(clinic_id),
            sqlstate=sqlstate,
        )
        raise SlotUnavailableError(
            "Horário indisponível devido a solicitação simultânea. Tente novamente."
        ) from exc
    if sqlstate == LOCK_NOT_AVAILABLE:
        BOOKING_CONFLICTS_TOTAL.labels(reason="lock_timeout").inc()
        logger.warning(
            "booking_db_lock_timeout",
            clinic_id=str(clinic_id),
            sqlstate=sqlstate,
        )
        raise SlotUnavailableError(
            "Agenda temporariamente ocupada. Tente novamente em instantes."
        ) from exc


class BookingService:
    """Transactional appointment creation, validation, idempotency, and audit service."""

    def __init__(self, *, session: AsyncSession, clock: Clock) -> None:
        self._session = session
        self._clock = clock
        self._avail_repo = AvailabilityRepository(session)
        self._repo = BookingRepository(session)
        self._audit = AuditService(session)

    async def create_appointment(
        self,
        *,
        user: AuthenticatedUser,
        payload: AppointmentCreateRequest,
        idempotency_key: str | None = None,
        ip: str | None = None,
        request_id: str | None = None,
    ) -> AppointmentResponse:
        if user.clinic_id is None:
            raise AuthorizationError("Usuário não está vinculado a uma clínica.")
        if payload.is_walk_in and not authorize(user, Action.APPOINTMENTS_CREATE_WALK_IN):
            raise AuthorizationError("Sem permissão para criar atendimento de encaixe (walk-in).")

        clinic_id = user.clinic_id
        now = self._clock.now()
        idempotency_row_id: uuid.UUID | None = None

        if idempotency_key is not None and idempotency_key.strip():
            key_hash = _hash_idempotency_key(idempotency_key)
            request_hash = _hash_create_payload(payload)
            await self._repo.delete_expired_idempotency_key(
                clinic_id=clinic_id,
                user_id=user.user_id,
                route=_CREATE_ROUTE_KEY,
                key_hash=key_hash,
                now=now,
            )
            idempotency_row_id = await self._repo.try_insert_idempotency_key(
                clinic_id=clinic_id,
                user_id=user.user_id,
                route=_CREATE_ROUTE_KEY,
                key_hash=key_hash,
                request_hash=request_hash,
                expires_at=now + _IDEMPOTENCY_TTL,
            )
            if idempotency_row_id is None:
                existing = await self._repo.get_idempotency_key(
                    clinic_id=clinic_id,
                    user_id=user.user_id,
                    route=_CREATE_ROUTE_KEY,
                    key_hash=key_hash,
                )
                if existing is None or existing.appointment_id is None:
                    raise ConflictError(
                        "Requisição idêntica em andamento. Tente novamente.",
                        error_code="idempotency_in_progress",
                    )
                if existing.request_hash != request_hash:
                    raise ConflictError(
                        "Idempotency-Key já utilizada com parâmetros diferentes.",
                        error_code="idempotency_conflict",
                    )
                replayed = await self._repo.get_appointment_by_id(
                    clinic_id, existing.appointment_id
                )
                if replayed is None:
                    raise NotFoundError("Agendamento da chave de idempotência não encontrado.")
                return AppointmentResponse.model_validate(replayed)

        clinic = await self._avail_repo.get_clinic(clinic_id)
        if clinic is None:
            raise NotFoundError("Clínica não encontrada.")

        patient = await self._repo.get_active_patient(clinic_id, payload.patient_id)
        if patient is None:
            raise NotFoundError("Paciente não encontrado.")

        professional = await self._avail_repo.get_active_professional(
            clinic_id, payload.professional_id
        )
        if professional is None:
            raise NotFoundError("Profissional não encontrado.")

        service = await self._avail_repo.get_active_service(clinic_id, payload.service_id)
        if service is None:
            raise NotFoundError("Serviço não encontrado.")

        if not await self._avail_repo.professional_offers_service(
            clinic_id, payload.professional_id, payload.service_id
        ):
            raise AppError(
                "Profissional não realiza o serviço selecionado.",
                status_code=422,
                error_code="service_not_offered_by_professional",
                title="Serviço incompatível com o profissional",
            )

        if payload.room_id is not None:
            room = await self._repo.get_active_room(clinic_id, payload.room_id)
            if room is None:
                raise NotFoundError("Sala não encontrada.")

        if payload.payment_type == PaymentType.CONVENIO and payload.insurance_id is not None:
            insurance = await self._repo.get_active_insurance(clinic_id, payload.insurance_id)
            if insurance is None:
                raise NotFoundError("Convênio não encontrado.")

        try:
            await self._repo.set_local_lock_timeout(get_settings().BOOKING_LOCK_TIMEOUT_SECONDS)
            await self._repo.acquire_advisory_locks(
                compute_booking_lock_keys(
                    professional_id=payload.professional_id,
                    room_ids=[payload.room_id],
                )
            )
        except DBAPIError as exc:
            _handle_booking_db_conflict(
                exc=exc,
                clinic_id=clinic_id,
                event_name="appointment_lock_conflict",
            )
            raise

        ends_at, occupied_until = await self._validate_slot_for_professional(
            clinic_id=clinic_id,
            professional_id=payload.professional_id,
            clinic_timezone=clinic.timezone,
            slot_step_minutes=clinic.slot_step_minutes,
            min_booking_notice_minutes=clinic.min_booking_notice_minutes,
            booking_horizon_days=clinic.booking_horizon_days,
            duration_minutes=service.duration_minutes,
            buffer_minutes=service.buffer_minutes,
            starts_at=payload.starts_at,
            is_walk_in=payload.is_walk_in,
            now=now,
        )

        appointment = Appointment(
            clinic_id=clinic_id,
            patient_id=payload.patient_id,
            professional_id=payload.professional_id,
            service_id=payload.service_id,
            room_id=payload.room_id,
            insurance_id=payload.insurance_id,
            payment_type=payload.payment_type.value,
            starts_at=payload.starts_at,
            ends_at=ends_at,
            occupied_until=occupied_until,
            status=AppointmentStatus.PENDENTE.value,
            source=AppointmentSource.STAFF.value,
            is_walk_in=payload.is_walk_in,
            created_by=user.user_id,
        )

        await self._persist_new_appointment(
            clinic_id=clinic_id,
            appointment=appointment,
            actor_user_id=user.user_id,
            actor_type="user",
            ip=ip,
            request_id=request_id,
        )

        if idempotency_row_id is not None:
            await self._repo.finalize_idempotency_key(
                idempotency_id=idempotency_row_id,
                appointment_id=appointment.id,
                status_code=201,
            )

        await self._session.flush()
        await self._session.refresh(appointment)
        return AppointmentResponse.model_validate(appointment)

    async def create_portal_appointment(
        self,
        *,
        clinic_id: uuid.UUID,
        patient_id: uuid.UUID,
        professional_id: uuid.UUID,
        service_id: uuid.UUID,
        starts_at: datetime,
        token_hash: str,
        token_expires_at: datetime,
        ip: str | None = None,
        request_id: str | None = None,
    ) -> AppointmentResponse:
        """Create a portal appointment reusing staff slot validation, SAVEPOINT, and audit."""
        clinic = await self._avail_repo.get_clinic(clinic_id)
        if clinic is None:
            raise NotFoundError("Clínica não encontrada.")

        professional = await self._avail_repo.get_active_professional(clinic_id, professional_id)
        if professional is None or not professional.public_bookable:
            raise NotFoundError("Profissional não encontrado.")

        service = await self._avail_repo.get_active_service(clinic_id, service_id)
        if service is None:
            raise NotFoundError("Serviço não encontrado.")

        if not await self._avail_repo.professional_offers_service(
            clinic_id, professional_id, service_id
        ):
            raise AppError(
                "Profissional não realiza o serviço selecionado.",
                status_code=422,
                error_code="service_not_offered_by_professional",
                title="Serviço incompatível com o profissional",
            )

        now = self._clock.now()
        try:
            await self._repo.set_local_lock_timeout(get_settings().BOOKING_LOCK_TIMEOUT_SECONDS)
            await self._repo.acquire_advisory_locks(
                compute_booking_lock_keys(
                    professional_id=professional_id,
                    room_ids=[],
                )
            )
        except DBAPIError as exc:
            _handle_booking_db_conflict(
                exc=exc,
                clinic_id=clinic_id,
                event_name="appointment_portal_lock_conflict",
            )
            raise

        ends_at, occupied_until = await self._validate_slot_for_professional(
            clinic_id=clinic_id,
            professional_id=professional_id,
            clinic_timezone=clinic.timezone,
            slot_step_minutes=clinic.slot_step_minutes,
            min_booking_notice_minutes=clinic.min_booking_notice_minutes,
            booking_horizon_days=clinic.booking_horizon_days,
            duration_minutes=service.duration_minutes,
            buffer_minutes=service.buffer_minutes,
            starts_at=starts_at,
            is_walk_in=False,
            now=now,
        )

        appointment = Appointment(
            clinic_id=clinic_id,
            patient_id=patient_id,
            professional_id=professional_id,
            service_id=service_id,
            room_id=None,
            insurance_id=None,
            payment_type=PaymentType.PARTICULAR.value,
            starts_at=starts_at,
            ends_at=ends_at,
            occupied_until=occupied_until,
            status=AppointmentStatus.PENDENTE.value,
            source=AppointmentSource.PORTAL.value,
            is_walk_in=False,
            token_hash=token_hash,
            token_expires_at=token_expires_at,
            created_by=None,
        )
        await self._persist_new_appointment(
            clinic_id=clinic_id,
            appointment=appointment,
            actor_user_id=None,
            actor_type="patient",
            ip=ip,
            request_id=request_id,
        )
        await self._session.flush()
        await self._session.refresh(appointment)
        return AppointmentResponse.model_validate(appointment)

    async def _persist_new_appointment(
        self,
        *,
        clinic_id: uuid.UUID,
        appointment: Appointment,
        actor_user_id: uuid.UUID | None,
        actor_type: str,
        ip: str | None,
        request_id: str | None,
    ) -> None:
        try:
            async with self._session.begin_nested():
                self._repo.add_appointment(appointment)
                await self._session.flush()
        except DBAPIError as exc:
            _handle_booking_db_conflict(
                exc=exc,
                clinic_id=clinic_id,
                event_name="appointment_exclusion_conflict",
            )
            raise

        self._repo.add_status_history(
            AppointmentStatusHistory(
                clinic_id=clinic_id,
                appointment_id=appointment.id,
                from_status=None,
                to_status=AppointmentStatus.PENDENTE.value,
                changed_by=actor_user_id,
            )
        )
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type=actor_type,
            action="appointment.created",
            entity="appointment",
            entity_id=appointment.id,
            after={
                "professional_id": str(appointment.professional_id),
                "service_id": str(appointment.service_id),
                "room_id": str(appointment.room_id) if appointment.room_id else None,
                "starts_at": appointment.starts_at.isoformat(),
                "occupied_until": appointment.occupied_until.isoformat(),
                "status": appointment.status,
                "is_walk_in": appointment.is_walk_in,
                "source": appointment.source,
            },
            ip=ip,
            request_id=request_id,
        )

    @staticmethod
    def _build_patient_summary(
        patient: Patient,
        *,
        include_contact: bool,
    ) -> AppointmentPatientSummary:
        return AppointmentPatientSummary(
            id=patient.id,
            full_name=patient.full_name,
            phone_e164=patient.phone_e164 if include_contact else None,
            email=patient.email if include_contact else None,
        )

    @classmethod
    def _build_read_response(
        cls,
        appointment: Appointment,
        patient: Patient,
        *,
        include_contact: bool,
    ) -> AppointmentReadResponse:
        base = AppointmentResponse.model_validate(appointment)
        return AppointmentReadResponse(
            **base.model_dump(),
            patient=cls._build_patient_summary(patient, include_contact=include_contact),
        )

    async def list_appointments(
        self,
        *,
        user: AuthenticatedUser,
        query: AppointmentListQuery,
    ) -> tuple[list[AppointmentReadResponse], int]:
        if user.clinic_id is None:
            raise AuthorizationError("Usuário não está vinculado a uma clínica.")

        clinic_id = user.clinic_id
        effective_prof_id = query.professional_id

        if user.role == Role.PROFESSIONAL:
            if not authorize(user, Action.APPOINTMENTS_READ_OWN):
                raise AuthorizationError("Sem permissão para consultar agendamentos.")
            if user.professional_id is None:
                return [], 0
            effective_prof_id = user.professional_id
        elif not authorize(user, Action.APPOINTMENTS_READ_ALL):
            raise AuthorizationError("Sem permissão para listar agendamentos da clínica.")

        start_utc: datetime | None = None
        end_utc: datetime | None = None
        if query.date_from is not None or query.date_to is not None:
            clinic = await self._avail_repo.get_clinic(clinic_id)
            if clinic is None:
                raise NotFoundError("Clínica não encontrada.")
            if query.date_from is not None:
                start_utc = local_wall_time_to_utc(
                    query.date_from,
                    time(0, 0),
                    clinic.timezone,
                    fold=0,
                    nonexistent_policy="shift_forward",
                )
            if query.date_to is not None:
                end_utc = local_wall_time_to_utc(
                    query.date_to + timedelta(days=1),
                    time(0, 0),
                    clinic.timezone,
                    fold=1,
                    nonexistent_policy="shift_forward",
                )

        rows, total = await self._repo.list_appointments_with_patient(
            clinic_id=clinic_id,
            start_utc=start_utc,
            end_utc=end_utc,
            professional_id=effective_prof_id,
            patient_id=query.patient_id,
            status=query.status.value if query.status is not None else None,
            limit=query.limit,
            offset=query.offset,
        )
        include_contact = authorize(user, Action.PATIENTS_CONTACT_VIEW)
        items = [
            self._build_read_response(appt, patient, include_contact=include_contact)
            for appt, patient in rows
        ]
        return items, total

    async def get_appointment(
        self,
        *,
        user: AuthenticatedUser,
        appointment_id: uuid.UUID,
    ) -> AppointmentDetailResponse:
        if user.clinic_id is None:
            raise AuthorizationError("Usuário não está vinculado a uma clínica.")

        clinic_id = user.clinic_id
        if user.role == Role.PROFESSIONAL:
            if not authorize(user, Action.APPOINTMENTS_READ_OWN):
                raise AuthorizationError("Sem permissão para consultar agendamentos.")
        elif not authorize(user, Action.APPOINTMENTS_READ_ALL):
            raise AuthorizationError("Sem permissão para consultar agendamentos.")

        row = await self._repo.get_appointment_detail_with_patient(clinic_id, appointment_id)
        if row is None:
            raise NotFoundError("Agendamento não encontrado.")
        appt, patient = row

        if user.role == Role.PROFESSIONAL and not belongs_to_professional(
            user, appt.professional_id
        ):
            raise NotFoundError("Agendamento não encontrado.")

        include_contact = authorize(user, Action.PATIENTS_CONTACT_VIEW)
        base_read = self._build_read_response(appt, patient, include_contact=include_contact)
        ordered_history = sorted(appt.status_history, key=lambda h: (h.changed_at, h.id))
        return AppointmentDetailResponse(
            **base_read.model_dump(),
            status_history=[
                AppointmentStatusHistoryResponse.model_validate(item)
                for item in ordered_history
            ],
        )

    async def transition_status(
        self,
        *,
        user: AuthenticatedUser,
        appointment_id: uuid.UUID,
        to_status: AppointmentStatus,
        reason: str | None = None,
        ip: str | None = None,
        request_id: str | None = None,
    ) -> tuple[AppointmentResponse, bool]:
        """Atomically transition appointment status, append history, and record audit."""
        if user.clinic_id is None:
            raise AuthorizationError("Usuário não está vinculado a uma clínica.")

        clinic_id = user.clinic_id
        appt = await self._repo.get_appointment_for_update(clinic_id, appointment_id)
        if appt is None:
            raise NotFoundError("Agendamento não encontrado.")

        current, target = authorize_status_transition(
            user=user,
            resource_professional_id=appt.professional_id,
            current_status=appt.status,
            target_status=to_status,
        )

        cleaned_reason = reason.strip() if reason is not None else None
        if cleaned_reason == "":
            cleaned_reason = None

        if target == AppointmentStatus.CANCELADO and (
            cleaned_reason is None or len(cleaned_reason) < 3
        ):
            raise AppError(
                "Motivo do cancelamento deve ter pelo menos 3 caracteres.",
                status_code=422,
                error_code="cancellation_reason_required",
                title="Motivo obrigatório",
            )

        now = self._clock.now()
        appt.status = target.value
        appt.updated_at = now
        if target == AppointmentStatus.CANCELADO:
            appt.cancelled_reason = cleaned_reason

        self._repo.add_status_history(
            AppointmentStatusHistory(
                clinic_id=clinic_id,
                appointment_id=appt.id,
                from_status=current.value,
                to_status=target.value,
                changed_by=user.user_id,
                reason=cleaned_reason,
                changed_at=now,
            )
        )
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=user.user_id,
            actor_type="user",
            action=(
                "appointment.cancelled"
                if target == AppointmentStatus.CANCELADO
                else "appointment.status_changed"
            ),
            entity="appointment",
            entity_id=appt.id,
            before={"status": current.value},
            after={"status": target.value, "has_reason": cleaned_reason is not None},
            ip=ip,
            request_id=request_id,
        )

        await self._session.flush()
        await self._session.refresh(appt)
        return AppointmentResponse.model_validate(appt), target in SLOT_RELEASING_STATUSES

    async def _validate_slot_for_professional(
        self,
        *,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
        clinic_timezone: str,
        slot_step_minutes: int,
        min_booking_notice_minutes: int,
        booking_horizon_days: int,
        duration_minutes: int,
        buffer_minutes: int,
        starts_at: datetime,
        is_walk_in: bool,
        now: datetime,
        exclude_appointment_id: uuid.UUID | None = None,
    ) -> tuple[datetime, datetime]:
        """Validate time, notice, horizon, working hours, blocks, and conflicts."""
        ensure_not_in_past(starts_at, clock=self._clock)
        if not is_walk_in:
            ensure_min_booking_notice(
                starts_at,
                min_notice_minutes=min_booking_notice_minutes,
                clock=self._clock,
            )
            ensure_within_booking_horizon(
                starts_at,
                horizon_days=booking_horizon_days,
                clock=self._clock,
            )

        ends_at = starts_at + timedelta(minutes=duration_minutes)
        occupied_until = ends_at + timedelta(minutes=buffer_minutes)
        validate_appointment_span(starts_at, occupied_until)

        local_day = utc_to_clinic_local(starts_at, clinic_timezone).date()
        working_hours = await self._avail_repo.list_working_hours(clinic_id, professional_id)
        weekday_windows = [
            (wh.start_time, wh.end_time)
            for wh in working_hours
            if wh.weekday == local_day.weekday()
        ]
        working_windows = build_working_windows_for_day(
            local_day=local_day,
            timezone_name=clinic_timezone,
            weekday_windows=weekday_windows,
        )

        window_start_utc = starts_at - timedelta(hours=1)
        window_end_utc = occupied_until + timedelta(hours=1)
        blocks = await self._avail_repo.list_schedule_blocks(
            clinic_id=clinic_id,
            professional_id=professional_id,
            window_start_utc=window_start_utc,
            window_end_utc=window_end_utc,
        )
        occupied_intervals = await self._avail_repo.list_active_appointment_intervals(
            clinic_id=clinic_id,
            professional_id=professional_id,
            window_start_utc=window_start_utc,
            window_end_utc=window_end_utc,
            exclude_appointment_id=exclude_appointment_id,
        )

        is_valid, reason = validate_booking_interval(
            candidate_start=starts_at,
            duration_minutes=duration_minutes,
            buffer_minutes=buffer_minutes,
            working_windows=working_windows,
            blocks=blocks,
            occupied_appointments=occupied_intervals,
            slot_step_minutes=slot_step_minutes,
            mode="walk_in" if is_walk_in else "normal",
            now=now,
        )
        if not is_valid:
            if reason in ("conflict_with_appointment", "conflict_with_block"):
                raise SlotUnavailableError(
                    "Horário indisponível devido a conflito com agenda ou bloqueio."
                )
            raise AppError(
                "Horário fora da grade ou expediente permitido para o profissional.",
                status_code=422,
                error_code=reason or "invalid_booking_slot",
                title="Horário inválido para agendamento",
            )
        return ends_at, occupied_until

    async def reschedule_appointment(
        self,
        *,
        user: AuthenticatedUser,
        appointment_id: uuid.UUID,
        payload: AppointmentRescheduleRequest,
        ip: str | None = None,
        request_id: str | None = None,
    ) -> AppointmentResponse:
        """Atomically reschedule an appointment using FOR UPDATE and SAVEPOINT."""
        if user.clinic_id is None:
            raise AuthorizationError("Usuário não está vinculado a uma clínica.")

        clinic_id = user.clinic_id
        appt_ref = await self._repo.get_appointment_by_id(clinic_id, appointment_id)
        if appt_ref is None:
            raise NotFoundError("Agendamento não encontrado.")

        try:
            await self._repo.set_local_lock_timeout(get_settings().BOOKING_LOCK_TIMEOUT_SECONDS)
            await self._repo.acquire_advisory_locks(
                compute_booking_lock_keys(
                    professional_id=appt_ref.professional_id,
                    room_ids=[appt_ref.room_id, payload.room_id],
                )
            )
            appt = await self._repo.get_appointment_for_update(clinic_id, appointment_id)
        except DBAPIError as exc:
            _handle_booking_db_conflict(
                exc=exc,
                clinic_id=clinic_id,
                event_name="appointment_reschedule_lock_conflict",
            )
            raise
        if appt is None:
            raise NotFoundError("Agendamento não encontrado.")
        if (
            appt.professional_id != appt_ref.professional_id
            or appt.room_id != appt_ref.room_id
        ):
            raise SlotUnavailableError(
                "Agendamento alterado simultaneamente. Tente novamente."
            )

        ensure_reschedulable_status(appt.status)

        clinic = await self._avail_repo.get_clinic(clinic_id)
        if clinic is None:
            raise NotFoundError("Clínica não encontrada.")

        professional = await self._avail_repo.get_active_professional(
            clinic_id, appt.professional_id
        )
        if professional is None:
            raise NotFoundError("Profissional não encontrado.")

        service = await self._avail_repo.get_active_service(clinic_id, appt.service_id)
        if service is None:
            raise NotFoundError("Serviço não encontrado.")

        if payload.room_id is not None:
            room = await self._repo.get_active_room(clinic_id, payload.room_id)
            if room is None:
                raise NotFoundError("Sala não encontrada.")

        now = self._clock.now()

        ends_at, occupied_until = await self._validate_slot_for_professional(
            clinic_id=clinic_id,
            professional_id=appt.professional_id,
            clinic_timezone=clinic.timezone,
            slot_step_minutes=clinic.slot_step_minutes,
            min_booking_notice_minutes=clinic.min_booking_notice_minutes,
            booking_horizon_days=clinic.booking_horizon_days,
            duration_minutes=service.duration_minutes,
            buffer_minutes=service.buffer_minutes,
            starts_at=payload.starts_at,
            is_walk_in=appt.is_walk_in,
            now=now,
            exclude_appointment_id=appt.id,
        )

        before_snapshot = {
            "starts_at": appt.starts_at.isoformat(),
            "ends_at": appt.ends_at.isoformat(),
            "occupied_until": appt.occupied_until.isoformat(),
            "room_id": str(appt.room_id) if appt.room_id else None,
            "reschedule_count": appt.reschedule_count,
        }

        try:
            async with self._session.begin_nested():
                appt.starts_at = payload.starts_at
                appt.ends_at = ends_at
                appt.occupied_until = occupied_until
                appt.room_id = payload.room_id
                appt.reschedule_count += 1
                appt.updated_at = now
                await self._session.flush()
        except DBAPIError as exc:
            _handle_booking_db_conflict(
                exc=exc,
                clinic_id=clinic_id,
                event_name="appointment_reschedule_exclusion_conflict",
            )
            raise

        self._repo.add_status_history(
            AppointmentStatusHistory(
                clinic_id=clinic_id,
                appointment_id=appt.id,
                from_status=appt.status,
                to_status=appt.status,
                changed_by=user.user_id,
                reason=payload.reason,
                changed_at=now,
            )
        )
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=user.user_id,
            actor_type="user",
            action="appointment.rescheduled",
            entity="appointment",
            entity_id=appt.id,
            before=before_snapshot,
            after={
                "starts_at": appt.starts_at.isoformat(),
                "ends_at": appt.ends_at.isoformat(),
                "occupied_until": appt.occupied_until.isoformat(),
                "room_id": str(appt.room_id) if appt.room_id else None,
                "reschedule_count": appt.reschedule_count,
                "has_reason": payload.reason is not None,
            },
            ip=ip,
            request_id=request_id,
        )

        await self._session.flush()
        await self._session.refresh(appt)
        return AppointmentResponse.model_validate(appt)
