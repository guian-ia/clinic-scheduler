from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import (
    UNIQUE_VIOLATION,
    AuthorizationError,
    ConflictError,
    NotFoundError,
    extract_pg_sqlstate,
)
from app.core.rbac import Action, Role, authorize
from app.core.tenancy import AuthenticatedUser
from app.models import Appointment, Patient
from app.repositories.patients import PatientRepository
from app.schemas.patients import (
    PatientAppointmentSummary,
    PatientConsentExport,
    PatientCreateRequest,
    PatientExportResponse,
    PatientResponse,
    PatientUpdateRequest,
)
from app.services.audit import AuditService


def to_patient_response(patient: Patient, *, include_contact: bool) -> PatientResponse:
    parsed_birth_date: date | None = None
    if patient.birth_date_enc:
        parsed_birth_date = date.fromisoformat(patient.birth_date_enc)

    return PatientResponse(
        id=patient.id,
        clinic_id=patient.clinic_id,
        full_name=patient.full_name,
        phone_e164=patient.phone_e164 if include_contact else None,
        email=patient.email if include_contact else None,
        birth_date=parsed_birth_date,
        notes=patient.notes_enc,
        anonymized_at=patient.anonymized_at,
        created_at=patient.created_at,
        updated_at=patient.updated_at,
    )


def _require_clinic_id(user: AuthenticatedUser) -> uuid.UUID:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    return user.clinic_id


class PatientService:
    """Business logic for patient records, encryption, scoping, and LGPD compliance."""

    def __init__(self, session: AsyncSession, clock: Clock) -> None:
        self._session = session
        self._repo = PatientRepository(session)
        self._audit = AuditService(session)
        self._clock = clock

    async def list_patients(
        self,
        *,
        user: AuthenticatedUser,
        limit: int,
        offset: int,
        search: str | None = None,
    ) -> tuple[list[PatientResponse], int]:
        clinic_id = _require_clinic_id(user)
        scoped_prof: uuid.UUID | None = None
        if user.role == Role.PROFESSIONAL:
            if user.professional_id is None:
                return [], 0
            scoped_prof = user.professional_id

        rows, total = await self._repo.list_patients(
            clinic_id=clinic_id,
            limit=limit,
            offset=offset,
            search=search,
            scoped_professional_id=scoped_prof,
        )
        include_contact = user.role == Role.PROFESSIONAL or authorize(
            user, Action.PATIENTS_CONTACT_VIEW
        )
        return [to_patient_response(row, include_contact=include_contact) for row in rows], total

    async def _get_scoped_patient(
        self,
        user: AuthenticatedUser,
        patient_id: uuid.UUID,
    ) -> Patient:
        clinic_id = _require_clinic_id(user)
        patient = await self._repo.get_by_id(clinic_id, patient_id)
        if patient is None:
            raise NotFoundError("Paciente não encontrado.")
        if user.role == Role.PROFESSIONAL:
            if user.professional_id is None:
                raise AuthorizationError("Profissional sem vínculo ativo.")
            allowed = await self._repo.has_appointment_with_professional(
                clinic_id,
                patient_id,
                user.professional_id,
            )
            if not allowed:
                raise AuthorizationError("Profissional só pode acessar seus próprios pacientes.")
        return patient

    async def get_patient(self, user: AuthenticatedUser, patient_id: uuid.UUID) -> PatientResponse:
        patient = await self._get_scoped_patient(user, patient_id)
        include_contact = user.role == Role.PROFESSIONAL or authorize(
            user, Action.PATIENTS_CONTACT_VIEW
        )
        return to_patient_response(patient, include_contact=include_contact)

    async def create_patient(
        self,
        *,
        user: AuthenticatedUser,
        payload: PatientCreateRequest,
        ip: str | None,
        request_id: str | None,
    ) -> PatientResponse:
        clinic_id = _require_clinic_id(user)
        now = self._clock.now()
        patient = Patient(
            clinic_id=clinic_id,
            full_name=payload.full_name.strip(),
            phone_e164=payload.phone_e164,
            email=payload.email,
            birth_date_enc=payload.birth_date.isoformat() if payload.birth_date else None,
            notes_enc=payload.notes.strip() if payload.notes is not None else None,
            created_at=now,
            updated_at=now,
        )
        self._repo.add(patient)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            if extract_pg_sqlstate(exc) == UNIQUE_VIOLATION:
                raise ConflictError("Já existe um paciente com este telefone na clínica.") from exc
            raise

        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=user.user_id,
            actor_type="user",
            action="patient.created",
            entity="patient",
            entity_id=patient.id,
            after={"created": True},
            ip=ip,
            request_id=request_id,
        )
        include_contact = authorize(user, Action.PATIENTS_CONTACT_VIEW)
        return to_patient_response(patient, include_contact=include_contact)

    async def update_patient(
        self,
        *,
        user: AuthenticatedUser,
        patient_id: uuid.UUID,
        payload: PatientUpdateRequest,
        ip: str | None,
        request_id: str | None,
    ) -> PatientResponse:
        clinic_id = _require_clinic_id(user)
        patient = await self._repo.get_by_id(clinic_id, patient_id)
        if patient is None:
            raise NotFoundError("Paciente não encontrado.")
        if patient.anonymized_at is not None:
            raise ConflictError("Paciente anonimizado não pode ser alterado.")

        updates = payload.model_dump(exclude_unset=True)
        if updates:
            if "full_name" in updates and updates["full_name"] is not None:
                patient.full_name = str(updates["full_name"]).strip()
            if "phone_e164" in updates and updates["phone_e164"] is not None:
                patient.phone_e164 = str(updates["phone_e164"])
            if "email" in updates:
                patient.email = updates["email"]
            if "birth_date" in updates:
                bd = updates["birth_date"]
                patient.birth_date_enc = bd.isoformat() if isinstance(bd, date) else None
            if "notes" in updates:
                notes = updates["notes"]
                patient.notes_enc = notes.strip() if isinstance(notes, str) else None
            patient.updated_at = self._clock.now()

            try:
                await self._session.flush()
            except IntegrityError as exc:
                if extract_pg_sqlstate(exc) == UNIQUE_VIOLATION:
                    raise ConflictError(
                        "Já existe um paciente com este telefone na clínica."
                    ) from exc
                raise

            await self._audit.record(
                clinic_id=clinic_id,
                actor_user_id=user.user_id,
                actor_type="user",
                action="patient.updated",
                entity="patient",
                entity_id=patient.id,
                after={"updated_fields": sorted(updates.keys())},
                ip=ip,
                request_id=request_id,
            )

        include_contact = authorize(user, Action.PATIENTS_CONTACT_VIEW)
        return to_patient_response(patient, include_contact=include_contact)

    async def list_patient_appointments(
        self,
        *,
        user: AuthenticatedUser,
        patient_id: uuid.UUID,
        limit: int,
        offset: int,
    ) -> tuple[list[Appointment], int]:
        clinic_id = _require_clinic_id(user)
        await self._get_scoped_patient(user, patient_id)
        scoped_prof = user.professional_id if user.role == Role.PROFESSIONAL else None
        return await self._repo.list_appointments(
            clinic_id=clinic_id,
            patient_id=patient_id,
            limit=limit,
            offset=offset,
            scoped_professional_id=scoped_prof,
        )

    async def export_patient(
        self,
        *,
        user: AuthenticatedUser,
        patient_id: uuid.UUID,
        ip: str | None,
        request_id: str | None,
    ) -> PatientExportResponse:
        clinic_id = _require_clinic_id(user)
        patient = await self._repo.get_by_id(clinic_id, patient_id)
        if patient is None:
            raise NotFoundError("Paciente não encontrado.")

        consents = await self._repo.list_consents(clinic_id, patient_id)
        appointments, _ = await self._repo.list_appointments(
            clinic_id=clinic_id,
            patient_id=patient_id,
            limit=1000,
            offset=0,
        )
        now = self._clock.now()
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=user.user_id,
            actor_type="user",
            action="patient.lgpd_exported",
            entity="patient",
            entity_id=patient.id,
            after={"appointments_count": len(appointments), "consents_count": len(consents)},
            ip=ip,
            request_id=request_id,
        )
        return PatientExportResponse(
            exported_at=now,
            patient=to_patient_response(patient, include_contact=True),
            consents=[PatientConsentExport.model_validate(c) for c in consents],
            appointments=[PatientAppointmentSummary.model_validate(a) for a in appointments],
        )

    async def anonymize_patient(
        self,
        *,
        user: AuthenticatedUser,
        patient_id: uuid.UUID,
        ip: str | None,
        request_id: str | None,
    ) -> PatientResponse:
        clinic_id = _require_clinic_id(user)
        patient = await self._repo.get_by_id(clinic_id, patient_id)
        if patient is None:
            raise NotFoundError("Paciente não encontrado.")
        if patient.anonymized_at is not None:
            return to_patient_response(patient, include_contact=False)

        now = self._clock.now()
        synthetic_phone = f"+999{str(patient.id.int % 10**11).zfill(11)}"
        patient.full_name = "Paciente Anonimizado"
        patient.phone_e164 = synthetic_phone
        patient.email = None
        patient.birth_date_enc = None
        patient.notes_enc = None
        patient.anonymized_at = now
        patient.updated_at = now
        await self._session.flush()

        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=user.user_id,
            actor_type="user",
            action="patient.lgpd_anonymized",
            entity="patient",
            entity_id=patient.id,
            after={"anonymized_at": now.isoformat()},
            ip=ip,
            request_id=request_id,
        )
        return to_patient_response(patient, include_contact=False)
