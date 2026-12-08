from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_client_ip, get_tenant_session, require_clinic_permission
from app.core.clock import Clock, get_clock
from app.core.errors import AuthorizationError
from app.core.rbac import Action
from app.core.tenancy import AuthenticatedUser
from app.schemas.common import PaginatedResponse
from app.schemas.patients import (
    PatientAppointmentSummary,
    PatientCreateRequest,
    PatientExportResponse,
    PatientResponse,
    PatientUpdateRequest,
)
from app.services.patients import PatientService

router = APIRouter(prefix="/patients", tags=["Pacientes"])


def _ensure_clinic(user: AuthenticatedUser) -> AuthenticatedUser:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    return user


@router.get("", response_model=PaginatedResponse[PatientResponse], summary="Listar pacientes")
async def list_patients(
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.PATIENTS_READ_OWN)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    search: str | None = None,
) -> PaginatedResponse[PatientResponse]:
    clinic_user = _ensure_clinic(user)
    items, total = await PatientService(session, clock).list_patients(
        user=clinic_user,
        limit=limit,
        offset=offset,
        search=search,
    )
    return PaginatedResponse(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "",
    response_model=PatientResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Cadastrar paciente",
)
async def create_patient(
    payload: PatientCreateRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.PATIENTS_WRITE))],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> PatientResponse:
    clinic_user = _ensure_clinic(user)
    request_id = getattr(request.state, "request_id", None)
    return await PatientService(session, clock).create_patient(
        user=clinic_user,
        payload=payload,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )


@router.get("/{patient_id}", response_model=PatientResponse, summary="Detalhar paciente")
async def get_patient(
    patient_id: uuid.UUID,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.PATIENTS_READ_OWN)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> PatientResponse:
    clinic_user = _ensure_clinic(user)
    return await PatientService(session, clock).get_patient(clinic_user, patient_id)


@router.patch("/{patient_id}", response_model=PatientResponse, summary="Atualizar paciente")
async def update_patient(
    patient_id: uuid.UUID,
    payload: PatientUpdateRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.PATIENTS_WRITE))],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> PatientResponse:
    clinic_user = _ensure_clinic(user)
    request_id = getattr(request.state, "request_id", None)
    return await PatientService(session, clock).update_patient(
        user=clinic_user,
        patient_id=patient_id,
        payload=payload,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )


@router.get(
    "/{patient_id}/appointments",
    response_model=PaginatedResponse[PatientAppointmentSummary],
    summary="Histórico de agendamentos do paciente",
)
async def list_patient_appointments(
    patient_id: uuid.UUID,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.PATIENTS_READ_OWN)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedResponse[PatientAppointmentSummary]:
    clinic_user = _ensure_clinic(user)
    items, total = await PatientService(session, clock).list_patient_appointments(
        user=clinic_user,
        patient_id=patient_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[PatientAppointmentSummary.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{patient_id}/export",
    response_model=PatientExportResponse,
    summary="Exportar dados do paciente (LGPD)",
)
async def export_patient(
    patient_id: uuid.UUID,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.PATIENTS_LGPD_EXPORT, allow_suspended=True)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> PatientExportResponse:
    clinic_user = _ensure_clinic(user)
    request_id = getattr(request.state, "request_id", None)
    return await PatientService(session, clock).export_patient(
        user=clinic_user,
        patient_id=patient_id,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )


@router.post(
    "/{patient_id}/anonymize",
    response_model=PatientResponse,
    summary="Anonimizar dados do paciente (LGPD)",
)
async def anonymize_patient(
    patient_id: uuid.UUID,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.PATIENTS_LGPD_ANONYMIZE)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> PatientResponse:
    clinic_user = _ensure_clinic(user)
    request_id = getattr(request.state, "request_id", None)
    return await PatientService(session, clock).anonymize_patient(
        user=clinic_user,
        patient_id=patient_id,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
